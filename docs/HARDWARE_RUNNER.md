# Hardware runner

Some checks only mean something on a real server. A self-hosted GitHub Actions runner next to a
Kiboto install runs five every night (`.github/workflows/hardware.yml`), in this order:

1. **Budgets** (PERF-10, `scripts/hardware_budgets.py`): idle CPU, wakeups and processes started,
   for the whole app container (every process in its cgroup, sampled each second), the backend's
   memory and what the AI servers the app uses hold when nobody chats, over a 5-minute soak.
   Connections from the machine itself (the healthcheck, a probe or a front-panel display that
   comes through Docker's port proxy) don't count as someone using the app. Pull requests get
   a shorter version in CI: one idle minute of a freshly started backend, where starting more
   than 10 processes a minute fails the run.
2. **Spin-down** (PERF-2, `scripts/hardware_spindown.py`): for 30 minutes, whether a spinning disk
   that has been idle long enough to sleep sees I/O while the Kiboto backend does storage I/O.
   It only reads kernel counters (`/proc/diskstats`, `/sys/block/*/queue/rotational`, the
   `io.stat` of the app container's cgroup); it never sends a command to a drive, so it can't wake one or put
   one to sleep. "No I/O" stands in for "asleep", since the spin state can't be read without
   asking the drive.
3. **Vector index** (AI-18, `scripts/vector_bench.py`): search time (p95) and recall of the vector
   index at 100,000 and 1,000,000 made-up chunks, in a temporary database in the results folder;
   no model and no array disk.
4. **Graphics chip** (gpuchip-1, `scripts/hardware_chip_check.py`): "Use the graphics chip"'s
   one-clip test on the machine's Intel render node: a 5-second clip, once as H.264 and once as HEVC,
   decoded on the chip (`h264_qsv`, `hevc_qsv`), resized there (`vpp_qsv`) and encoded there
   (`h264_qsv`), then checked for frame count, size and brightness. It needs FFmpeg and PyAV built
   with VA-API, which only the amd64 image has (packaging/pyav), so the check fetches the amd64
   image built for the commit under test from the registry (`scripts/image_rootfs.py`: its `sha-`
   tag, its revision label checked, each layer checked against its digest, without Docker) and runs
   the test in that image's own Python, FFmpeg and PyAV, started through the image's dynamic loader.
   Only the libraries, Python and the app's Python packages are unpacked, under
   `tmp-chip/` in the results folder, and kept until the next image replaces them. The log says
   PASS or FAIL per codec; the numbers (frames, size, bytes, brightness, seconds) go to `chip/` in
   the results folder. A codec that fails, Quick Sync not opening or no render node passed in fails
   the run; a commit whose image is not published yet is a SKIP with a warning.
5. **AI eval** (AI-16, `scripts/hardware_ai_eval.py`): the search and answer eval
   (`tests/rag_eval`, all sets and the documents set) against the embedder and chat server this
   install uses, compared with this machine's own last result. It only sends questions; it never
   installs, pulls or changes a model.

## Physical test reports

The [Kiboto OS hardware matrix](HARDWARE_MATRIX.md) tracks individual hardware and release
combinations. A Debian live USB can identify drivers. Only a physical Kiboto OS test can supply
a result. Keep VM runs, Companion installations and the runner's private measurements separate.

### Prepare a draft locally

Use an existing report from `scripts/hardware_report.sh` for the machine under test. Keep
the raw report private, including any kernel messages. From the repository root run

```sh
python3 scripts/hardware_matrix.py draft < report.txt
```

The converter reads standard input offline and prints a draft with the boot mode, recognized
storage buses and network drivers. It sends nothing. Check the output before sharing it.
An empty list means no recognized value was found. Leave any unperformed check as `untested`.

### Describe what you observed

Only use a spare machine and disposable disks for beta tests. In a public Kiboto issue, name
the commercial model or board, Kiboto OS release and test date. State what passed and what
failed. Omit identifiers, addresses, file paths and logs. Never paste a raw report.

| Check | What counts as a pass |
| --- | --- |
| Install | Setup finished and the first sign-in worked. |
| Restart | The machine started again from its system disk with settings intact. |
| Ethernet | A second device reached the desktop over the wired connection. |
| Drives | Each expected storage disk appeared separately and a test file could be read back. |
| Sleep | A rotational disk was observed staying asleep during idle monitoring. A quiet counter alone is inconclusive. |
| Update | The issue identifies the previous release and the test file remained readable after the update. |
| Rollback | The previous version started and the test file remained readable. |

### Review and publish

Verify each observation against its public issue. Add the reviewed draft to
[`docs/hardware-reports.json`](hardware-reports.json) with the target key from
[`TARGETS`](../scripts/hardware_matrix.py), `physical` set to `true`, the tested `version`
(such as `2.1.5`), `date` in YYYY-MM-DD format and numeric `issue`. Use one issue per
report. Set each result to `pass`, `fail` or `untested`. Add a new model to `TARGETS` only
after reviewing its public name. Keep earlier failures visible when adding a retest.

```sh
python3 scripts/hardware_matrix.py write
python3 scripts/hardware_matrix.py check
```

CI checks the source and generated page together. The checks run offline. A reviewer still
needs to verify that each issue exists and supports the recorded results.

## Safety

- The workflow runs only on its schedule or by hand, from `main`. It has no `pull_request`
  trigger, so code from a fork never reaches the machine. No other workflow uses the runner's
  label (`kiboto-hardware`), and the runner has no default labels.
- The runner joins the app's private Docker network (`kiboto_default`) so the AI eval
  can reach the model servers, which have no published ports and no sign-in; that is also why
  only code from `main` may run there.
- The runner container sees the host's `/proc` and cgroup folder read-only, a results folder and the graphics
  chip's render node (`/dev/dri/renderD128`, with that node's group added). It has no Docker socket, no
  host network, no access to your files, no sudo and no capabilities. The chip check downloads
  Kiboto's public image anonymously; it sends nothing about the machine.
- The repository is public, so its Actions logs are public: the log says only PASS or FAIL per
  budget. The measured numbers are written to the results folder on the machine.

## Setting it up

1. Build the image on the server, from the repository root (the app's Python packages for the AI
   eval are installed from `requirements.lock`):
   `docker build -t kiboto-hw-runner --build-context app=. tools/hardware-runner`
2. On GitHub: Settings → Actions → Runners → New self-hosted runner, copy the token.
3. Start it (the token is used once; the registration is kept in the state folder):

```bash
docker run -d --name kiboto-hw-runner --restart unless-stopped --hostname kiboto-hw \
  -e RUNNER_TOKEN=<token> -e HOST_PROC=/host/proc -e HW_RESULTS_DIR=/results \
  -v /proc:/host/proc:ro -v /sys/fs/cgroup:/host/cgroup:ro \
  -v /mnt/user/appdata/kiboto-hw-runner/state:/home/runner/state \
  -v /mnt/user/appdata/kiboto-hw-runner/results:/results \
  --device /dev/dri/renderD128 --group-add <the render node's group id> \
  --memory 1g --cap-drop ALL --security-opt no-new-privileges \
  --network kiboto_default kiboto-hw-runner
```

The group id is the number `stat -c %g /dev/dri/renderD128` prints on the server. Without the
render node the graphics-chip check fails the run.

When `requirements.lock` changes, rebuild the image and re-create the container the same way
(the state folder keeps the registration, so no new token is needed). Until then the AI eval
reports SKIP: it runs the app's own code and needs the packages that code was locked with.

Results: one JSON file per budget run in the results folder, `spindown/` and `ai/` for the
spin-down and AI checks. The AI eval keeps its baselines there too (`ai/baseline_<set>.json`); the first run, or a
run with another embedding or chat model, records a new one. Budgets can be tuned with
`HW_BUDGET_IDLE_CPU`, `HW_BUDGET_WAKEUPS`, `HW_BUDGET_BACKEND_MEMORY`, `HW_BUDGET_AI_MEMORY`. `HW_BUDGET_SPAWNS` sets the spawns budget.

CPU, spawns and backend memory are a hard gate (`--strict`); wakeups and the model servers'
memory only warn. Spawns are exact when the runner can ask the app: set `HW_METRICS_URL` (the
app's `/api/metrics` as the runner reaches it) and `HW_METRICS_TOKEN` (an API token with the
monitoring rights) in the runner's environment. Without them the runner lists processes four
times a second, which misses the shortest ones; the results file says which was used
(`spawns_counted`). A sampled count can identify an overrun but cannot pass the nightly gate.
The runner needs readable IPv4 and IPv6 TCP tables in both the app and host namespaces for
the entire soak. A missing or malformed table sets `viewers_observed` to false. Repeat the
sample after restoring visibility or when the last remote viewer disconnects.

The model servers' memory counts the servers the app uses, found by the host names it reaches
them by (`HW_AI_SERVERS`, default `kiboto-ovms,kiboto-ollama`); other programs' model servers on
the same machine are left out. When none of the names resolves, every model server on the
machine counts and the results file says `"ai_scope": "machine"`. A client that Docker's port
proxy relays is counted on the published port in the host's namespace (`HW_PUBLISHED_PORT`,
default the app's port, `HW_APP_PORT`).

The spin-down watch reads the app container's storage I/O from the host's cgroup folder,
mounted read-only at `/host/cgroup` (`HW_HOST_CGROUP`). The backend's own `/proc/<pid>/io`
can't stand in for it: the kernel lets only the process's own user, with at least its
capabilities, read that file, and the runner has neither. Without the mount the watch reports
`SKIP spindown (Kiboto's I/O counters are unreadable ...)`.

## When the runner falls behind

When checking a memory change, compare the same workload on a fresh server and after it has
served previews. Record peak memory separately from resident memory after closing the browser.
The 300 MB budget applies to the backend's resident memory at the end of the soak. A missing
or zero resident memory reading cannot pass the required check. Check the memory history for
changes in thread count alongside jumps in resident memory. Keep measurements in private logs.

**Hardware runner status** runs separately on a GitHub-hosted machine. It flags a gap if none
of the 30 most recent main-branch hardware runs started in the last 48 hours and succeeded.
Open its summary for the last five runs. A queue with no assigned runner tells you nothing
about the disks. Check the runner's online state, its `kiboto-hardware` label and its connection
before retrying Hardware budgets on main.

The scheduled measurements require samples. A missing strict budget, unavailable disk or
backend counters, or an unwritable results folder makes that step fail. Try again when the machine
is quiet. A spin-down warning still reports correlated I/O for review. It cannot prove which
process woke a disk. Check the individual results for the release candidate before signing off.
