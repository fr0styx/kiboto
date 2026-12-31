# AGENTS.md — Developer & AI Agent Guidelines for Kiboto

Welcome, Agent! This repository contains **Kiboto**, an enterprise-grade hardware orchestration suite, glassmorphic Web Desktop OS, and Docker management platform.

This document serves as your operational blueprint, covering the architecture, development invariants, testing protocols, and core philosophies necessary to build, debug, and maintain this codebase with zero regressions.

> **Changing anything people see?** Read [`docs/DESIGN.md`](docs/DESIGN.md) first: the design language (tone, colour tokens, windows and glass, phones, wording in five languages) and pictures of the approved board for every redesigned screen in [`docs/design/boards/`](docs/design/boards/). A screen with a board should end up looking like it; only the data may differ.


> **Work from the progress board.** [progress.kiboto.net](https://progress.kiboto.net) is Kiboto's one board: every decision, audit and piece of work is an item there, filed under a category (`ui`, `features`, `apps`, `fixes`, `security`, `speed`, `os`), with its steps and status. Its data is public at [progress.kiboto.net/data.json](https://progress.kiboto.net/data.json). This holds for every agent: Claude, Codex, Antigravity, Gemini or any other.
> 1. **Before you start**, find the item your work belongs to (its `id`, e.g. `feat-headscale`) and the step it moves.
> 2. **In every pull request**, add a line `Board: <item id> — <step>` (or `Board: none — <category>, <one-line title>` when no item fits yet, so a maintainer can add one).
> 3. **Audits and reviews** report findings as board rows: a round (date, kind, title, one-line summary) and items (category, area, plain public title, steps). A finding is not tracked until it is on the board.
> 4. Only maintainers change the board itself; your pull request tells them what to move.
> 5. **Every new or changed screen is kept on the design canvas.** Kiboto's design canvas is the record of every screen. A pull request that adds or changes a screen, window, dialog, card or phone layout follows the approved design language (docs/DESIGN.md) and attaches screenshots of each changed screen: desktop, plus phone when it has a phone layout. Maintainers draw those screens on the canvas before the change counts as done.

---

## 1. Core Philosophy & Architectural Invariants

### 1.1 Hardware & OS Agnosticism (HAL & PAL)
- **Universal Hardware**: The toolkit runs on custom appliance NAS hardware (Zettlab D4/D6/D8, Aoostar WTR Pro / R1) **and** generic DIY homelab servers (Fractal, Jonsbo, Supermicro, SilverStone, Mini-PCs, ARM64 SBCs).
- **Universal Host OS**: Seamlessly coexists on **Unraid**, **Ubuntu/Debian**, **TrueNAS SCALE**, **Proxmox VE**, **Alpine**, and **FygoOS** (Kiboto Companion, in a container), and is the machine's own service on **Kiboto OS** (Debian 13, from the install image or `install.sh`; see docs/KIBOTO_OS.md).
- **The Invariant**: **Never hardcode assumptions about host OS or physical peripherals.**
  - If a physical LCD (`/dev/fb0`), ARGB lightbar (`/dev/ttyACM0`), or front Copy button is missing, the application **must** run in headless mode without crashing, throwing unhandled exceptions, or spamming error logs.
  - The UI must dynamically detect peripheral presence and hide appliance-only menus, settings drawers, and desktop icons when hardware is not detected (MCU and FB raw peripheral badges are omitted from the top bar to maintain a clean desktop workspace).
  - Storage logic must adapt dynamically: show Unraid array widgets when on Unraid, and Btrfs RAID / ZFS / mdadm topology when on generic Linux.

### 1.2 Thermal & Disk Spindown Safety Invariant
- **Never Wake Sleeping Hard Drives**: Querying disk temperatures or S.M.A.R.T. health must **never** spin up sleeping drive platters.
  - Always execute `smartctl` with the `-n standby` flag.
  - Exit code `2` from `smartctl` indicates the drive is in `SLEEP` or `STANDBY`. Respect this state and return cached or standby indicators.
- **Zero RPM Standby Safety**:
  - Hard drive bay exhaust fans may enter Zero RPM mode **only** when all drives in the zone are spun down and temperatures are below threshold.
  - **CPU fan (`pwm3`) is strictly inviolable**: It must **never** be shut down under any condition.
  - **Emergency Thermal Clamp**: If any component reaches $\ge 80^\circ\text{C}$, the fan curve calculation in `fans.py` unconditionally clamps to maximum hardware PWM (`183`).

### 1.3 Keyed DOM Reconciliation (Frontend Table Performance)
- Container tables and disk inventories use `reconcileKeyedTable()` to avoid DOM destruction, flickering, and loss of input/selection state.
- **Row Dataset Invariant**: Any state rendered in table row HTML (e.g. `hasUpdate`, `state`, `name`, `id`) **must** be mirrored on `tr.dataset` (e.g. `tr.dataset.hasUpdate = '1'`).
- In `updateContainerRow()`, always check if dataset attributes have changed (`prevHasUpdate !== hasUpdate`). If changed, re-render the inner row (`tr.innerHTML = buildContainerRowInner(...)`) so the DOM immediately reflects changes without requiring a full browser page reload.

### 1.4 Cryptographic Security & Secrets Redaction
- **Password Hashing**: RFC 9106 Argon2id (`m=64MB, t=3, p=4`) with transparent legacy rehash on valid login.
- **Secrets Redaction Invariant**: Tokens (`zat_...`), SMTP passwords, bot tokens, and webhook URLs must **never** be exposed in plaintext in API responses. Mask them (e.g. `zat_****` or `********`).
- **Database**: SQLite operates in Write-Ahead Logging (WAL) mode with `busy_timeout=15000` and thread-safe connection pooling.

### 1.5 Strict Theme & Style Isolation
- The application provides two distinct styling layers:
  1. **Web Desktop Workspace**: Nine colour palettes and thirteen optional collections, each dark, light and true black, generated by `scripts/themes.py` into `frontend/src/styles/themes/`.
  2. **Physical LCD Framebuffer (`/dev/fb0`) & Mini-LCD Canvas**: Dedicated palette scoped strictly to `#screen` and `#mini-lcd-canvas`.
- Changes to the desktop appearance must **never** cascade into or corrupt the physical LCD front-panel display.

### 1.6 Host Power & Test Execution Isolation Invariant
- **Never trigger physical host power operations during test execution**:
  - Test suites (`pytest`, `vitest`) must **never** trigger real host power transitions (`reboot`, `powerdown`, `shutdown`).
  - `trigger_power_action()` in `backend/api/system.py` and `signal_host_powerdown()` in `backend/services/alert_rules.py` / `backend/services/ups_watchdog.py` unconditionally short-circuit if `TESTING == "1"` or `KIBOTO_TEST_MODE == "1"`.
  - All unit/integration tests exercising power endpoints (`/api/system/reboot`, `/api/system/shutdown`) **must** wrap calls in `unittest.mock.patch("backend.api.system.trigger_power_action", return_value=True)`.

---

## 2. Repository Layout & Key Directories

```
kiboto/
├── backend/
│   ├── main.py                     # Entry point: the FastAPI app, middleware, routers and daemons
│   ├── auth.py                     # Session validation, cookie handling, reverse proxy auth
│   ├── users_db.py                 # SQLite WAL multi-user store, Argon2id, RBAC roles
│   ├── db.py                       # Time-series SQLite database (metrics, SMART history)
│   ├── api/                        # REST API routers
│   │   ├── auth.py                 # Login, logout, TOTP 2FA, session management
│   │   ├── docker.py               # Containers, Compose stacks, updates, terminal, prune
│   │   ├── storage.py              # PAL storage pools, physical disks, bay slots
│   │   ├── notifications.py        # Apprise multi-channel alerts & test endpoints
│   │   ├── backup.py               # Backup tasks, snapshots, restore
│   │   ├── fans.py                 # Fan curves, acoustic profiles, Zero RPM
│   │   ├── led.py                  # ARGB lightbar effects & serial packet dispatch
│   │   ├── system.py               # System reboot, powerdown, diagnostics bundle
│   │   └── wallpapers.py           # Wallpaper gallery upload, active set, deletion
│   ├── hardware/                   # Hardware Abstraction Layer (HAL)
│   │   ├── disks.py                # lsblk discovery, SMART parsing, temperature polling
│   │   ├── fans.py                 # sysfs hwmon PWM controls, thermal watchdog
│   │   ├── led.py                  # WS2812B serial protocol handler (/dev/ttyACM0)
│   │   ├── screen.py               # Memory-mapped /dev/fb0 rendering & sleep timers
│   │   ├── ups.py                  # Native NUT TCP client (port 3493) & failsafes
│   │   ├── pal_storage.py          # Platform Abstraction Layer (Btrfs, Unraid, ZFS)
│   │   └── smart_engine.py         # Multi-protocol SMART runner (SATA, NVMe, SAS, UAS)
│   └── services/                   # Background services & business engines
│       ├── compose_synthesizer.py  # Reverse-engineers docker-compose.yml from containers
│       ├── container_mutator.py    # Atomic container recreation, port config & rollback
│       ├── docker_cleanup.py       # Docker prune & storage reclamation
│       ├── notifications.py        # Apprise dispatcher & deduplication engine
│       ├── rclone_engine.py        # Multi-cloud remote FUSE mounting
│       └── stats_collector.py      # Real-time host metrics collector & SSE broadcaster
├── frontend/
│   ├── index.html                  # Main Web Desktop HTML template & modal definitions
│   ├── src/
│   │   ├── main.js                 # Frontend boot, SSE subscriber, window initialization
│   │   ├── api.js                  # Fetch wrapper with token injection & error toasts
│   │   ├── state.js                # Shared client-side reactive state & event subscriptions
│   │   ├── i18n.js                 # t(), plurals, language loading; strings live in locales/*.js
│   │   ├── locales/                # en, de, fr, es, zh (every user-facing string in all five)
│   │   ├── ui/primitives.js        # Button, Field, Card, PaneHeader builders (docs/UI_PRIMITIVES.md)
│   │   ├── style.css               # Imports styles/*.css in cascade order (keep the order)
│   │   ├── styles/                 # CSS per area; 50-components.css holds the kb-* components and colour tokens
│   │   ├── windows/                # Markup of lazily loaded windows (Settings, hardware drawer)
│   │   └── components/             # Modular desktop components
│   │       ├── dock.js             # macOS-style dock, window drag/snap, taskbar
│   │       ├── management.js       # Settings window shell; each pane lives in management/*.js
│   │       ├── container-modal.js  # Tabbed Container Inspector & Compose Stack editor
│   │       ├── chassis-visualizer.js # Parametric 2.5D chassis SVG digital twin
│   │       ├── auth.js             # Multi-user login chooser, 2FA challenge, auto-lock
│   │       └── settings.js         # Hardware Settings drawer (Fans, LED, LCD, Media)
│   └── src/__tests__/              # Vitest suites (about 800 files, 3,700+ tests)
├── static/                         # Production assets generated by `npm run build`
├── scripts/                        # Codemods and ratchets (light_theme, ui_ratchets, import_cycles, ...)
├── tests/                          # Backend Pytest suite (about 8,000 tests); test_docs_paths.py checks this tree
├── docs/                           # Architecture, API, and deployment documentation
│   ├── INSTALLATION.md             # Multi-platform deployment guide
│   ├── API.md                      # REST API & SSE contracts
│   └── ARCHITECTURE.md             # System threading & concurrency model
└── docker-compose.linux.yml        # Standard production Docker Compose stack
```

---

## 3. Development & Execution Protocol

### 3.1 Where Commands Run
- Run git, builds, linters and test suites **on the machine that physically hosts the repository** (your dev box or NAS), in the repository root.
- Host-specific details (hostnames, IPs, SSH users, mount paths) are **never committed**. Keep them in your own untracked notes or shell environment, not in this file.
- The examples below assume you are in the repository root and the app container is named `kiboto` (the default `container_name` in the Compose files). Adjust if yours differs.

### 3.2 Network Share Rule
> [!CRITICAL]
> **Never run `git` (or builds/tests) inside a copy of the repo mounted over SMB/NFS** (e.g. a NAS share mounted on a laptop). Network file locking can corrupt the git index and loose objects, and editors leave `.fuse_hidden*` artifacts behind. Open a shell on the host that owns the files and run commands there.

### 3.3 The Frontend Build & Deploy Lifecycle
Whenever you modify files in `frontend/src/` or `frontend/index.html`:
1. **Run the Vitest tests tied to your change** (the pull request's CI runs them all, §4.0):
   ```bash
   node ./node_modules/vitest/dist/cli.js related <changed files> --run
   ```
2. **Compile the production bundle**:
   ```bash
   npm run build
   ```
3. **Copy built assets to the running container** (dev deployments only):
   ```bash
   docker cp ./static/. kiboto:/app/static/
   ```
4. **Verify container response** (replace `8082` if you changed `PORT`):
   ```bash
   curl -sI http://127.0.0.1:8082 | head -n 5
   ```

---

## 4. Testing & Verification Gates

### 4.0 Where tests run
Every agent (Claude, Codex, Gemini/Antigravity, people) works the same way:
- **On your machine, before you open a pull request**: the lint and type checks (§4.2 Step 1, the frontend
  lints and `npm run lint:types`, `python scripts/pyright_ratchet.py`) and **only the tests tied to your change**:
  `node ./node_modules/vitest/dist/cli.js related <changed files> --run`, the pytest files of the modules you
  changed, and new tests that fail on the old code. Do not run the whole frontend or backend suite locally.
- **The pull request's CI is the one full run and the gate**: every unit test with the coverage floors and the
  changed-lines rules, the frontend tests in parts, and the browser tests in six parts of two lanes
  (accessibility included; `scripts/e2e_lanes.py` gives each lane a test server of its own, on the address in
  `KIBOTO_E2E_BASE`, so a browser test never names a port and never counts on another test's changes). A push
  to `main` of a commit whose pull request run passed does not repeat those tests (the `plan` job in
  `.github/workflows/ci.yml`), nor does a squashed pull request that was up to date with `main`: its files are
  exactly the ones its run tested. It builds, checks and publishes the image. Version tags and direct pushes
  run everything.
- **One Python unit suite**, on Debian 13's Python (the Python Kiboto OS and the image run), in a Debian 13
  container with coverage.
- **The Kiboto OS checks** (a real install, the update from the last release and Secure Boot, in virtual machines;
  `.github/workflows/os-install.yml`) run on every version tag, every night on the newest `main` build
  (`.github/workflows/os-nightly.yml`), and on a push to `main` only when it changes a Kiboto OS file (or when the
  change cannot be read): `packaging/*`, `Dockerfile`, `.dockerignore`, `requirements*.lock`,
  `scripts/os_install_check.sh`, `scripts/iso_install_check.sh`, `scripts/os_kvm_drills.sh`,
  `scripts/os_upgrade_data.py`, `scripts/os_people_trials.py`,
  `scripts/update_start.py`, `scripts/native_bundle.sh`, `scripts/stamp_installer.sh`, `scripts/ci_wait_build.sh`,
  `app.py`, `backend/runtime.py`, `backend/door.py`, `backend/door_places.py`, `backend/first_run.py`,
  `backend/os_installer/**`, `backend/hardware/pal_storage.py`, `backend/hardware/pal/base.py`,
  `backend/hardware/pal/detect.py`, `backend/hardware/pal/drive_*.py`,
  `backend/hardware/pal/generic_linux.py`, `backend/hardware/pal/pool_rules.py`,
  `backend/hardware/pal/system_disk.py`, `backend/services/host_services.py`,
  `backend/services/install_defaults.py`, `backend/services/*door*.py`, `backend/services/native_update.py`,
  `backend/services/native_bundle.py`, `backend/services/nvidia_driver.py`, `backend/services/self_updater.py`,
  `backend/services/safe_update.py`, `backend/services/system_disk_*.py`, `backend/services/system_reset*.py`,
  `backend/services/update_*.py`, `backend/services/package_work.py`, `backend/services/release_floor.py`,
  `backend/services/image_signature.py`, `backend/services/boot_*.py`, `backend/services/host_boot.py`,
  `backend/services/secure_boot.py`, `backend/services/pools_at_boot.py`, `backend/services/web_user.py`,
  `backend/services/debian_updates.py`, `.github/workflows/ci.yml`, `.github/workflows/os-install.yml`,
  `.github/workflows/os-nightly.yml`. Keep this list and `OS_PATHS` in `ci.yml` the same
  (`tests/test_ci_release_gates.py` checks it).
- **Behaviour that needs a real machine** (host door operations, storage, virtual machines, updates) gets a trial
  on a test machine or virtual machine, not a run of the browser suite.
- **`main` takes only commits whose pull request's CI passed**: a repository ruleset requires the pull request's
  test jobs, and administrators bypass it only by merging a pull request. So every agent ships through a pull
  request, never a direct push. Renaming a CI job that is a required check means updating the ruleset in the same
  change.
- **One pull request per topic, and the owner reviews it before it is merged.** Never mix topics in one pull
  request. When its checks are green it waits: do not merge it, and do not turn on auto-merge, until the owner
  has said yes to that pull request. A yes covers the version that was reviewed: if anything but an update from
  `main` changes after it, ask again. Every commit on `main` installs itself on machines that follow Edge.
- **Channels follow `main`, not branches** (no long-lived development branch): every commit on `main` is Edge,
  `main` once the nightly Kiboto OS checks passed is Preview (the git tag `preview` and `:preview`, moved only by
  `.github/workflows/os-nightly.yml`), and version tags are Stable.

### 4.1 The Zero-Broken-Tests & Lint Invariant
Before committing any changes or concluding a task, the lints below must pass on your machine and every suite must pass in the pull request's CI (§4.0). CI (`.github/workflows/ci.yml`) checks:
- **Python**: `ruff check` and `ruff format --check`; `python scripts/pyright_ratchet.py` (no file may get worse); `python scripts/silent_except.py` (silent `except: pass` may not grow).
- **Backend tests**: pytest with coverage on Debian 13's Python (floor 81 %), and **80 % of the backend lines a change touches must be covered** (diff coverage; 60 % for changed frontend lines). A mechanical rewrite of untested lines fails this: prefer a change that leaves those lines alone.
- **Frontend**: `npm run lint:js`, `npm run format:check` (oxfmt; `npm run format` fixes it), `npm run lint:i18n`, `npm run lint:types`, `npm run lint:css`, the Vitest suite (`npm test`, in CI), `npm run build` (the first page load must stay under 221 kB, `npm run budget`).
- **Ratchets that only go down** (each test names the script that updates its baseline): hard-coded colours (`tests/test_light_theme.py`), inline styles and class-less buttons per file (`tests/test_ui_ratchets.py`), import cycles including imports inside functions (`tests/test_arch6_import_cycles.py`), places that ignore errors (`tests/test_arc4_ignored_errors.py`), text below 13 px (`tests/test_type_scale.py`).
- **API contract**: `/api/v1` is published from `docs/openapi-v1.json`; `tests/test_arc7_openapi_snapshot.py` fails on any change until you run `python scripts/openapi_snapshot.py --update` (removed operations break API clients: say so in the release notes). Response fields every recorded response had are required in `backend/models/responses.py` (regenerate with `scripts/gen_response_models.py`).
- **End-to-end**: Playwright journeys, axe accessibility checks (wizard, Settings, drawer), a German keyboard journey and the keyboard journeys of `tests/test_e2e_journeys.py` (add a person, recovery sign-in, Files, delete and restore; German at 820 and 390 px) run in CI.
- **Nightly**: the Kiboto OS checks run on the newest `main` build (`.github/workflows/os-nightly.yml`); the unit suite runs in random order (`.github/workflows/nightly.yml`); reproduce a failure with `pytest --random-order=<seed>`. The hardware budgets run on a self-hosted runner (docs/HARDWARE_RUNNER.md).

### 4.2 Running Verification & Tests
All commands run from the repository root on the host (see §3.1).

#### Step 1: Run Python Lint & Format Checks (Mandatory before every commit):
```bash
npm run lint
```
To auto-fix any formatting issues automatically:
```bash
npm run format:py
```

#### Step 2: Run the Frontend Tests Tied to Your Change:
```bash
node ./node_modules/vitest/dist/cli.js related <changed files> --run
```
The whole suite (`npm test`) runs in the pull request's CI (§4.0); run it locally only when you change shared
test setup (configs, package files, test helpers).

#### Step 3: Run the Backend Tests Tied to Your Change:
```bash
docker exec -i kiboto python3 -m pytest -q /app/tests/test_<module>.py
```
The whole suite (`python3 -m pytest -q /app/tests`) runs in the pull request's CI.

#### Run Specific Frontend Test:
```bash
node ./node_modules/vitest/dist/cli.js run frontend/src/__tests__/<test_name>.test.js
```

#### Run Specific Backend Test:
```bash
docker exec -i kiboto python3 -m pytest -v /app/tests/test_docker_updates.py
```

### 4.3 Tests that pass on one machine and fail on another
CI and the release checks run on Linux, in the test image built from `docker-compose.dev.yml` (`kiboto:test`). A
laptop differs (macOS has no `/mnt` or `/boot`, no `qemu-img` or OVMF firmware, temp folders under `/private`,
and drive-sleep checks that treat temp folders as asleep). Each rule below comes from a change that passed on a
laptop and then failed CI or the release checks:

1. **Golden files** (`tests/golden/*.json`, `KIBOTO_UPDATE_GOLDEN=1`) are recorded in the Linux test image only;
   `tests/golden_guard.py` refuses anywhere else. Several `test_arc5_*` recordings never match on macOS.
2. **Never read the machine's own files in a test.** Stub the function the code actually calls (for UEFI
   firmware that is `vm_host.ovmf_for`, which looks at real paths before `_find_ovmf_firmware`).
3. **No fixed waits.** A dialog that loads part of itself on demand draws it late on a busy machine: wait for
   that part (`vi.waitFor` on its mount; Playwright `wait_for` on its selector), not for N ticks.
4. **Playwright routes**: `page.route("**/api/x")` does not match `/api/x?light=1`. Use
   `re.compile(r".*/api/x(\?.*)?$")` when the page reads a URL with a query string, and wait at least one of the
   page's refresh intervals.
5. **A rebuilt component updates the end-to-end journeys** (`tests/test_e2e_*.py`) in the same change: search them
   for every class or id you rename or remove.
6. **Function length** (`tests/test_arc22_arch_ratchets.py`, 150 lines) counts the result of all changes together;
   several small additions to one long function can cross it. Prefer a small helper.
7. **Pyright** runs with `pyrightconfig.json`; library overloads count (PyAV: pass `"r"` to `av.open()` when you
   also pass `hwaccel=`).

---

## 5. Coding & Contribution Rules

### 5.1 Multilingual Localization (i18n)
- Every user-facing string added to the application **must** be localized across all 5 languages in `frontend/src/locales/*.js` (`npm run lint:i18n` checks it):
  1. English (`en`)
  2. German (`de`)
  3. Simplified Chinese (`zh`)
  4. French (`fr`)
  5. Spanish (`es`)
- Use `data-i18n="key"` in HTML templates or `t('key')` in JavaScript components.

### 5.2 Responsive & Modal Stacking Hierarchy
- **Window Stacking (`bringToFront`)**: Desktop application windows alternate dynamically between `z-index: 1000..4900`.
- **Slide Drawers**: Hardware Settings slide drawer renders at `z-index: 7100`.
- **Modal Dialogs**: Modals, confirmation toasts, and wizards render at `z-index: 9000..9500`.

### 5.3 Commit Messages & Release Engineering
- Use standard Conventional Commits:
  - `feat(scope): ...` for new features
  - `fix(scope): ...` for bug fixes
  - `docs(scope): ...` for documentation updates
  - `chore(release): vX.Y.Z - ...` for releases
- **Updating Releases**: When cutting a release, update `CHANGELOG.md` under `## vX.Y.Z (YYYY-MM-DD)` (no channel in the heading; see docs/RELEASING.md). The CI workflow automatically extracts this section to populate the GitHub Release notes.

### 5.4 Conventions the tests enforce
- **Colours**: use the semantic tokens (`--kb-text-*`, `--kb-line-N`, `--kb-glaze-N`, `--kb-shade-N`) from `50-components.css`. After adding a hard-coded colour, run `python scripts/light_theme.py convert`: it writes the token when one exists and a light-theme wrapper otherwise, then regenerates `58-light-palette.css`.
- **HTML from JavaScript**: write `el.innerHTML = html`...`` with `html` from `frontend/src/html.js`; it escapes every value (wrap your own trusted markup in `raw()`). Do not add `window.x = ...` globals: export the function or send an event. Both are ratcheted per file (`tests/test_ui_ratchets.py`).
- **Markup**: buttons are `.btn-pill-toggle` (variants `is-primary`, `is-danger`, `is-ghost`, `is-small`); build new markup with `frontend/src/ui/primitives.js` instead of inline styles. Text is at least 13 px.
- **Lazy windows**: a window's code, markup (`frontend/src/windows/`) and own stylesheet load on first use. Only move a stylesheet into a lazy bundle when `tests/test_lazy_css.py` says its cascade order cannot change.
- **Errors you carry on after**: `logger.debug("<module.function>: ignored error", exc_info=True)` (or `ignored("<where>")` from `backend/ignored_errors.py`) is counted, warned about once and shown in diagnostics. Do not add new ones where the error should be handled or reported.
- **Imports**: lower layers (`fsutil`, `state`, `config`) never import higher ones, not even inside functions; pass a callback instead (see `fsutil.CORRUPT_LISTENERS`).
- **Tests**: each test starts with a clean data folder and fresh hardware state (`tests/conftest.py`). A test that changes module globals restores them (use `monkeypatch`), so the suite passes in any order.
- **Feature matrix**: `docs/feature-matrix.json` is the one list of what Kiboto Companion (beside another NAS system, or on plain Linux) and Kiboto OS can each do. A change that adds, removes, repairs or breaks a feature on any of the three changes that file in the same commit; then run `python scripts/feature_matrix.py write`, which writes `docs/FEATURES.md` for GitHub and `docs/features.html` for the website (`tests/test_feature_matrix.py` fails when they are behind).
- **Fans**: the host-side fan watchdog (docs/FAN_WATCHDOG.md) reads the heartbeat the stats loop writes; keep `fan_heartbeat.beat()` in that loop.

---

## 6. Common Pitfalls & Solutions

| Pitfall | Cause | Correct Solution |
| :--- | :--- | :--- |
| Table row doesn't show badge after data updates | Keyed DOM reconciler reuses the existing `<tr>` node without detecting a change | Store state on `tr.dataset` (e.g. `tr.dataset.hasUpdate = '1'`) and trigger `tr.innerHTML = buildContainerRowInner(...)` in `updateContainerRow()` if dataset changed. |
| Hard drives spin up unexpectedly | Running raw `smartctl -A /dev/sdX` without power mode checks | Always pass `-n standby` (`smartctl -n standby -A ...`). If exit code is 2, skip reading to preserve standby. |
| CPU fan curve drops below safe threshold | Custom curve configured with 0 PWM at high temp | Hardware watchdog in `fans.py` overrides curve and enforces maximum PWM at $\ge 80^\circ\text{C}$. Never bypass this check. |
| Container build fails with missing fonts on LCD | Missing CJK or Emoji font packages in Dockerfile | Debian packages `fonts-noto-cjk` and `fonts-noto-color-emoji` are required to prevent tofu box glyphs (`□□□`). |
| Git commands freeze or the index corrupts | SMB/NFS file locking when the repo is used over a network share | Run all git operations in a shell on the host that owns the files (see §3.2). |
| The backend wakes up constantly at idle | A loop that sleeps in short slices, or reads the data folder every tick (on Unraid's `/mnt/user` FUSE share each access blocks) | Wait once per interval (`Event.wait(timeout)`); cache settings with `read_json_cached(..., max_age=SETTINGS_RECHECK_SECS)`; writes through `atomic_write_json` refresh the cache. |
| A test passes alone but fails in the full run | It relies on state another test left behind | Reset what it needs in a fixture; check with `pytest --random-order`. |
| A test passes on a laptop but fails in CI | It depends on the machine (files, mounts, speed) or a golden file was recorded on macOS | Follow §4.3; record golden files in the Linux test image. |

---

*Keep this guide updated as new subsystems and architecture patterns evolve. Happy coding!*
