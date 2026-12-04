# ADR 0012: Start order, with "wait until healthy"

- **Status:** Accepted, built (owner's answers 3 Dec 2026: A14 an app that started too early is
  restarted, the early ones in turn, once a late dependency is ready; A15 one shared order list for
  apps and virtual machines)
- **Date:** 2026-12-03
- **Decides:** how the parts of one app, and separate apps, start in order and wait for each
  other after a boot, a Docker restart or a restore

## Problem

- **Inside one app**, `compose_apply._order` sorts services by `depends_on`
  (`compose_apply.py:254`) but ignores its conditions: `apply_built` creates and starts every
  service in that order without waiting, and checks health only after all were started
  (`compose_apply.py:640-660`). A web service that needs its database ready starts too early,
  crashes, and the whole apply goes back. The restart path waits for each upstream to run or be
  healthy (`docker_stacks.execute_dependency_ordered_rolling_update`); the apply path does not.
- **Between apps** there is no order. At boot Docker starts every container with a restart
  policy at once: a reverse proxy before the apps it fronts, an *arr app before its download
  client or VPN, Immich before its database is up. Most retry; some stay broken until restarted.
- VMs have autostart (`main.py:363`); phase 2 adds their order and delay. Apps and VMs don't know
  about each other.

## What others do

- **Docker Compose:** `depends_on` with `condition: service_healthy`,
  `service_completed_successfully`, `service_started`.
- **Unraid:** a container start order by dragging rows, and a wait in seconds per container.
- **Proxmox:** start order and delay per VM; Synology VMM: autostart with delay.
- **Portainer, TrueNAS, CasaOS:** none beyond Compose.

## Proposed design

### Inside one app: honour the conditions

`compose_apply` reads the long form of `depends_on` (`condition`, `required`, `restart`) and, for
each service, waits before starting it:

- `service_healthy`: the dependency's health check says healthy (`_wait_running` with health);
- `service_completed_successfully`: the dependency exited 0 (an init or migration step;
  matches the one-shot detection of phase 2);
- `service_started` (and the short list form): as today.

A dependency that never gets there within its limit makes the apply go back, with the reason
("db did not become healthy in 2 minutes"). `required: false` lets the dependent start anyway.
Nothing changes for files without conditions.

### Between apps: "Start after", with Docker still in charge

Per app, in the inspector → **Start order**: **Start after** one or more other apps (or a VM),
and **wait until** *it is healthy* (falls back to *it runs* when it has no health check) or
*N seconds*, with a limit (default 3 minutes).

**Mechanism (proposed): Kiboto restarts the late ones.** Docker keeps every restart policy as it
is, so if Kiboto itself fails to start, the apps still start as they do today. After Docker
starts (a boot, a Docker update, power back after a cut), Kiboto walks the list in order: for an
app that waits for another, once that one is healthy (or the limit passed), Kiboto restarts the
waiting app **only if** it started before its dependency was ready (its `StartedAt` is earlier),
once. Kiboto notices a Docker start from the containers' start times and Docker's events.

**Not chosen as the default: Kiboto starts them itself.** Setting the restart policy to `no` and
starting apps in order is exact (no double start), but if Kiboto doesn't start, those apps stay
down, and crash recovery is lost. It could be a per-app option ("Hold until") later.

### Data and API

`data/start_order.json`: `{app: {"after": [{"kind": "app"|"vm", "name": "..."}], "wait": "healthy"|"seconds",
"seconds": 0, "limit": 180}}`, loops refused when saved. `GET/PUT /api/apps/{app}/start-order`,
`GET /api/apps/start-order` (the whole picture, drawn as a short list in order). Each run writes
one activity line: "After the start: 2 apps were restarted once their dependencies were ready".

### Mixing apps and VMs

An app may start after a VM (Zigbee2MQTT after a Home Assistant VM) and a VM after an app (a VM
whose disk is served by an iSCSI app). VMs wait through the phase 2 autostart; the same "after"
record links them.

## Safety and privacy

- Off by default: no app has an order until someone sets one; the Compose conditions change
  behaviour only for files that use them.
- Never restarts the machine; restarts only the apps that were set to wait, once per Docker start.
- Health checks run inside the containers; nothing reads the pools, nothing wakes drives.
- Changing the order needs `containers:manage`, or "Look after" on both apps (ADR 0010).

## Editions

- **Kiboto OS:** Docker starts with the machine; Kiboto runs right after it.
- **Companion:** Kiboto is itself a container and may start after the apps; the walk runs when
  Kiboto starts and finds a recent Docker start. Apps the host manages can be waited for, not
  restarted.

## Effort

**M** (Compose conditions S; start-after walk and its watch M; UI S).

## Risks

- Restarting an app that was fine wastes a minute. Mitigation: only when it started before its
  dependency was ready, and only once.
- An app without a health check gives "healthy" no meaning. Mitigation: the page says "waits until
  it runs" for those, and offers seconds.

## What to test on a VM

- A Compose file with `db` (health check) and `web` (`service_healthy`): web starts only after db
  is healthy; a db that never gets healthy makes the apply go back with that reason.
- An init service with `service_completed_successfully`.
- Three apps with an order; restart the VM: the late ones are restarted once, in order; the
  activity log says so.
- Kiboto stopped at boot: all apps still start (Docker's policies).
- App after VM: the app is restarted once the VM's guest agent answers.

## Owner's answers (3 Dec 2026)

1. Yes: Docker keeps starting the apps; an app that started before what it waits for was ready is
   restarted once, in turn (A14). "Hold until" stays for later.
2. One shared order list for apps and virtual machines (A15).

## As built

- **Inside one app** (`services/compose_apply.py`): `build` reads the long form of `depends_on`
  into each service's `after` (`condition`, `required`); an unknown condition is refused. Before a
  service is created, `apply_built` waits for each dependency: `service_healthy` (its health check,
  or "runs" when it has none), `service_completed_successfully` (exited 0; such one-shot parts
  count as done, not stopped, in the final check). One that never gets there makes the apply go
  back ("web waited for db, which did not become healthy in time"); `required: false` never
  holds a part back.
- **One list** (`services/start_order.py`, `<data>/start_order.json`): entries
  `{kind: app|vm, name, wait: healthy|seconds, seconds, limit}` in order; each starts after the
  ones above it. `wait` says what the next ones wait for after this one: healthy (an app's health
  checks, "runs" for 5 s without one; a machine's guest agent answering) or a number of seconds
  after it started, up to `limit` (default 180 s). At most 40 entries; a name twice or an unknown
  name is refused (an entry whose app is gone may stay until removed).
- **The walk** (daemon `StartOrder`): after Kiboto starts (waiting up to 3 minutes for Docker),
  then a light look every 2 minutes. An app counts as started anew when one of its running parts
  has a `StartedAt` the last walk did not see (kept in `<data>/start_order_seen.json`; saving the
  list counts what runs as seen, so a new order acts from the next start). Going down the list, an
  app started anew whose earliest part started before the entries above were ready is restarted
  (its parts in Compose's own `depends_on` order, Kiboto itself never), then waited for. When an
  entry above was already ready at the first look, the time it became ready comes from Docker's
  answer (start plus seconds; the first good health check after the last failed one). Parts a
  person stopped are left alone. One activity line names the apps restarted.
- **Machines**: in the walk after Kiboto's own start, a machine in the list that is set to start
  with the NAS (or that Kiboto shut down for a restart) is started at its turn, the same start as
  autostart (`main.start_vm_now`); autostart skips the machines in the list
  (`vm_qemu.autostart_plan(skip=...)`) and keeps its own order and wait for the others. Later walks
  never start a machine.
- Changing the list needs `containers:manage`; adding, moving or removing a machine also needs
  `vms:manage`. APIs: `GET /api/start-order` (the list, the apps and machines that can be added),
  `PUT /api/start-order {entries}`. The per-app routes of the proposal became the one list.
- Menu: an app's "···" menu → "Start order".
- **Whole-box restore** (4 Dec 2026): the apps a box restore brings back start in this list's order
  (`start_order.apps_in_order`; apps not in it after, by name), so a restore and a boot follow the
  same one order (ADR 0008).
