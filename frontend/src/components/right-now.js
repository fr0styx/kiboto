/**
 * Activity -> Right now (SET-27, Activity report section 4, tab 2): what the server is doing, in a
 * sentence, the jobs running and the apps using it most. Drawn from the live stats the page already
 * receives and /api/jobs (at most every 15 s); it redraws only while the tab is on screen.
 */
import { t } from '../i18n.js';
import { formatFixed } from '../format.js';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { state } from '../state.js';

const BUSY_PCT = 25;
const JOBS_EVERY_MS = 15000;
let _jobs = [];
let _jobsAt = 0;

/** A job's title in the reader's language (as the Jobs list says it; copied, not imported, so this
 *  lazy module pulls no first-load code into its own chunk). */
function jobName(job) {
  return job.title_id ? t(job.title_id, job.title || '', job.title_params || {}) : job.title || '';
}

/** The jobs running or waiting, at most five, with the most advanced first. */
export function runningJobs(data, n = 5) {
  const active = data && Array.isArray(data.active) ? data.active : [];
  return active
    .filter((j) => j && (j.status === 'running' || j.status === 'queued' || j.status === 'paused'))
    .sort((a, b) => (b.percent ?? -1) - (a.percent ?? -1))
    .slice(0, n);
}

/** Fetches the running jobs when the last look is older than 15 s; a failure keeps the last list. */
export async function refreshJobs(now = Date.now()) {
  if (now - _jobsAt < JOBS_EVERY_MS) return _jobs;
  _jobsAt = now;
  try {
    _jobs = runningJobs(await api.get('/api/jobs'));
  } catch (_) {
    /* the Jobs list is not reachable: keep what was there */
  }
  return _jobs;
}

/** How many processors (logical cores) the server has; Docker counts 100 % per core. */
export function coresOf(stats) {
  const n = Number(stats && stats.cpu && stats.cpu.cores);
  return Number.isFinite(n) && n >= 1 ? n : 1;
}

/** An app's share of the whole processor, 0 to 100, counted like the processor tile: Docker's
 *  figure is per core, so an app using four of eight cores said 400 % beside a 50 % processor. */
export function shareOf(c, cores) {
  return Math.max(0, Math.min(100, (Number(c && c.cpu_pct) || 0) / Math.max(1, Number(cores) || 1)));
}

/** An image's name as people know it ("nginx:1.27", not "docker.io/library/nginx:1.27"); copied
 *  from the catalog's, not imported, so this lazy module pulls no other code into its chunk. */
function imageRepo(image) {
  return String(image || '')
    .toLowerCase()
    .replace(/@sha256:[a-f0-9]+$/, '')
    .replace(/:[^/:]+$/, '')
    .replace(/^(docker\.io\/)?(library\/)?/, '');
}
const shortImage = (image) => String(image || '').replace(/^(docker\.io\/)?(library\/)?/, '');

// Docker's own made-up names ("peaceful_robinson"): they say nothing about the app
const MADE_UP_NAME = /^[a-z]+_[a-z]+\d*$/;
let _catalogNames = new Map(); // image -> the App Center's name for it
let _catalogAsked = false;

/** The name an app goes by here: its App Center name when Kiboto installed it from the catalog;
 *  Docker's made-up name with the image beside it when nothing else names it. */
export function appLabel(c, names = _catalogNames) {
  const name = String((c && c.name) || '');
  if (c && c.kiboto_app) {
    const known = names.get(imageRepo(c.image));
    if (known) return known;
  }
  if (c && !c.stack && !c.kiboto_app && c.image && MADE_UP_NAME.test(name)) return `${name} · ${shortImage(c.image)}`;
  return name;
}

/** The App Center's names, read once when an app it installed is listed; a failure keeps the
 *  container names (someone who may not see the catalog). */
export async function loadCatalogNames() {
  if (_catalogAsked) return _catalogNames;
  _catalogAsked = true;
  try {
    const res = await api.get('/api/docker/catalog');
    const apps = res?.templates || res?.apps || (Array.isArray(res) ? res : []);
    const names = new Map();
    for (const app of apps) {
      const repo = imageRepo(app && app.image);
      if (repo && app.name && !names.has(repo)) names.set(repo, String(app.name));
    }
    _catalogNames = names;
  } catch (_) {
    /* no catalog for this person: the container names stay */
  }
  return _catalogNames;
}

/** Whether this person manages the apps (and so may open an app's details); copied from the Apps
 *  window's check, not imported, for the same reason as imageRepo. */
function managesApps(user = /** @type {any} */ (globalThis).kibotoUser) {
  if (!user) return true;
  return (user.scopes || []).some(
    (s) => ['*', '*:read', 'system:view', 'system:config'].includes(s) || String(s).startsWith('containers:')
  );
}

/** The apps using the processor most (Kiboto's own parts left out), at most five. */
export function topApps(docker, n = 5) {
  return (Array.isArray(docker) ? docker : [])
    .filter((c) => c && c.state === 'running' && !c.kiboto_own)
    .sort((a, b) => (b.cpu_pct || 0) - (a.cpu_pct || 0))
    .slice(0, n);
}

/** One sentence on the processor, then one on the drives. */
export function rightNowSentences(stats) {
  const s = stats || {};
  const cpu = Number(s.cpu && s.cpu.util) || 0;
  const apps = topApps(s.docker, 1);
  const out = [];
  if (cpu < BUSY_PCT) {
    out.push(t('now.quiet', 'Quiet.'));
  } else if (apps[0] && shareOf(apps[0], coresOf(s)) >= cpu / 2) {
    // both are shares of the whole processor
    out.push(t('now.busy_app', 'The processor is busy: {app} is using most of it.', { app: appLabel(apps[0]) }));
  } else {
    out.push(t('now.busy', 'The processor is busy ({pct}%).', { pct: Math.round(cpu) }));
  }
  const mem = Number(s.mem && s.mem.pct) || 0;
  if (mem >= 90) out.push(t('now.mem_full', 'Memory is nearly full.'));
  const disks = (Array.isArray(s.disks) ? s.disks : []).filter((d) => d && !d.is_nvme);
  if (disks.length) {
    const asleep = disks.filter((d) => d.standby).length;
    const awake = disks.length - asleep;
    if (!awake) out.push(t('now.drives_asleep', 'The drives are asleep.'));
    else if (!asleep)
      out.push(
        t('now.drives_awake', '{n, plural, one {The drive is awake.} other {All # drives are awake.}}', { n: awake })
      );
    else
      out.push(
        t('now.drives_some', '{awake} awake, {asleep} asleep.', {
          awake: t('now.n_drives', '{n, plural, one {# drive} other {# drives}}', { n: awake }),
          asleep,
        })
      );
  }
  return out;
}

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** A thin bar for a share from 0 to 100; its width is a custom property, so no inline style text. */
function bar(pct, look = '') {
  const track = el('span', `right-now-bar${look ? ` is-${look}` : ''}`);
  track.setAttribute('aria-hidden', 'true');
  track.style.setProperty('--pct', `${Math.max(0, Math.min(100, Number(pct) || 0))}%`);
  return track;
}

function lookOf(pct) {
  return pct >= 90 ? 'bad' : pct >= 70 ? 'warn' : '';
}

/** A labelled figure: what it is, the value, and a line under it. */
function tile(label, value, sub = '', pct = null, cls = '') {
  const box = el('div', `right-now-tile${cls ? ` ${cls}` : ''}`);
  box.append(el('span', 'right-now-tile-label', label), el('span', 'right-now-tile-value', value));
  if (pct !== null) box.append(bar(pct, lookOf(pct)));
  if (sub) box.append(el('span', 'right-now-tile-sub', sub));
  return box;
}

/** Bytes a second in the reader's numbers ("1.2 MB/s"); copied from the chart's, not imported. */
export function rate(bytesSec) {
  let val = Number(bytesSec) || 0;
  if (val <= 0) return '0 B/s';
  const units = ['B/s', 'KB/s', 'MB/s', 'GB/s'];
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i++;
  }
  return `${formatFixed(val, i === 0 ? 0 : 1)} ${units[i]}`;
}

/** The network in and out now, from the live stats. */
function netTile(s) {
  const net = s.net || {};
  const rx = Number(net.rx_rate);
  const tx = Number(net.tx_rate);
  if (!Number.isFinite(rx) || !Number.isFinite(tx)) return null;
  const box = tile(t('mch.net_name', 'Network'), `↓ ${rate(rx)}`, `↑ ${rate(tx)}`);
  box.setAttribute('role', 'group');
  box.setAttribute('aria-label', t('now.net_said', 'Network: in {rx}, out {tx}', { rx: rate(rx), tx: rate(tx) }));
  return box;
}

/** The hottest reading: the processor or an awake drive, whichever is hotter, and which. */
export function hottest(s) {
  const st = s || {};
  let best = null;
  const cpu = Number(st.cpu && st.cpu.temp);
  if (Number.isFinite(cpu) && cpu > 0) best = { temp: cpu, what: t('now.cpu', 'Processor') };
  for (const d of Array.isArray(st.disks) ? st.disks : []) {
    const temp = Number(d && d.temp);
    if (!d || d.standby || !Number.isFinite(temp) || temp <= 0) continue;
    if (!best || temp > best.temp)
      best = { temp, what: t('now.hot_drive', 'Drive {name}', { name: d.name || d.dev || '' }) };
  }
  return best;
}

/** Kib's accelerator (a graphics processor or an NPU), only when the stats measure one. */
function accelTile(s) {
  const kind = s.ai_accelerator;
  const dev = kind === 'gpu' || kind === 'npu' ? s[kind] : null;
  const util = Number(dev && dev.util_pct);
  if (!dev || !dev.present || dev.util_pct == null || !Number.isFinite(util)) return null;
  const label = kind === 'gpu' ? t('now.accel_gpu', 'Graphics processor') : t('now.accel_npu', 'AI processor');
  return tile(label, `${Math.round(util)}%`, t('now.accel_sub', 'used by Kib'), util);
}

/** The load beside the cores it is shared by ("6.84 on 8 cores"), coloured by the load per core. */
function loadTile(s) {
  const load = loadLine(s);
  if (!load) return null;
  const cores = coresOf(s);
  const l = s.cpu.load_avg.map((v) => formatFixed(Number(v) || 0, 2));
  const perCore = ((Number(s.cpu.load_avg[0]) || 0) / cores) * 100;
  const box = tile(
    t('now.load_label', 'Load'),
    l[0],
    t('now.load_cores', '{n, plural, one {on # core} other {on # cores}}', { n: cores }),
    perCore
  );
  box.append(
    el('span', 'right-now-tile-sub', t('now.load_sub', '5 and 15 min: {rest}', { rest: l.slice(1).join(' · ') }))
  );
  box.classList.add('right-now-load');
  box.title = load;
  return box;
}

/** Processor, memory, Kib's accelerator, network, the hottest reading, drives and load at a glance. */
export function rightNowTiles(stats) {
  const s = stats || {};
  const out = [];
  const cpu = Number(s.cpu && s.cpu.util);
  if (Number.isFinite(cpu)) out.push(tile(t('now.cpu', 'Processor'), `${Math.round(cpu)}%`, '', cpu));
  const mem = Number(s.mem && s.mem.pct);
  if (Number.isFinite(mem)) {
    const used = Number(s.mem.used_gb) || 0;
    const total = Number(s.mem.total_gb) || 0;
    const sub = total
      ? t('now.mem_of', '{used} of {total} GB', { used: formatFixed(used, 1), total: formatFixed(total, 0) })
      : '';
    out.push(tile(t('now.mem', 'Memory'), `${Math.round(mem)}%`, sub, mem));
  }
  const hot = hottest(s);
  const disks = (Array.isArray(s.disks) ? s.disks : []).filter((d) => d && !d.is_nvme);
  out.push(
    accelTile(s),
    netTile(s),
    hot && tile(t('now.hottest', 'Hottest'), `${Math.round(hot.temp)} °C`, hot.what),
    disks.length
      ? tile(
          t('now.drives', 'Drives'),
          `${disks.filter((d) => !d.standby).length} / ${disks.length}`,
          t('now.drives_sub', 'awake')
        )
      : null,
    loadTile(s)
  );
  return out.filter(Boolean);
}

function panel(title, extra = null) {
  const box = el('section', 'right-now-panel');
  const head = el('div', 'right-now-panel-head');
  head.append(el('h4', 'right-now-h', title));
  if (extra) head.append(extra);
  box.append(head);
  return box;
}

function jobsBlock(jobs) {
  const open = /** @type {any} */ (globalThis).openJobsCentre;
  let btn = null;
  if (typeof open === 'function') {
    btn = el('button', 'btn-pill-toggle is-small right-now-open', t('now.jobs_open', 'Open the Tasks list'));
    btn.setAttribute('type', 'button');
    btn.addEventListener('click', () => open());
  }
  const box = panel(
    t('now.jobs_title', '{n, plural, one {# job running} other {# jobs running}}', { n: jobs.length }),
    btn
  );
  box.classList.add('right-now-jobs');
  const list = el('ul', 'right-now-rows');
  for (const j of jobs) {
    const li = el('li');
    const pct = typeof j.percent === 'number' ? Math.max(0, Math.min(100, j.percent)) : null;
    const what =
      j.status === 'queued'
        ? t('jobs.status_queued', 'Waiting')
        : j.status === 'paused'
          ? t('jobs.status_paused', 'Paused')
          : pct === null
            ? ''
            : `${formatFixed(pct, 0)}%`;
    const name = el('span', 'right-now-name', jobName(j));
    name.title = jobName(j);
    li.append(name, el('span', 'right-now-use', what));
    if (pct !== null && j.status === 'running') li.append(bar(pct));
    list.append(li);
  }
  box.append(list);
  return box;
}

/** One app's figures: its share of the whole processor, "≈ 4.8 cores" once it uses a whole core
 *  or more, and its memory. */
export function appUse(c, cores) {
  const pct = Number(c && c.cpu_pct) || 0;
  const parts = [`${formatFixed(shareOf(c, cores), 1)}%`];
  if (pct >= 100) {
    const n = Math.round(pct / 10) / 10;
    parts.push(
      t('now.cores_used', '{n, plural, one {≈ {cores} core} other {≈ {cores} cores}}', { n, cores: formatFixed(n, 1) })
    );
  }
  if (c && c.mem_used) parts.push(`${formatFixed(c.mem_used / (1024 * 1024), 0)} MB`);
  return parts.join(' · ');
}

function appsBlock(apps, cores) {
  const box = panel(t('now.apps_title', 'Apps by use'));
  box.classList.add('right-now-apps');
  const list = el('ol', 'right-now-rows');
  const canOpen = managesApps();
  for (const c of apps) {
    const li = el('li');
    const label = appLabel(c);
    const name = el('span', 'right-now-name', label);
    name.title = label;
    const row = canOpen && c.id ? el('button', 'right-now-row') : li;
    row.append(name, el('span', 'right-now-use', appUse(c, cores)), bar(shareOf(c, cores)));
    if (row !== li) {
      // the app's details, as the Apps window opens them
      row.setAttribute('type', 'button');
      row.setAttribute('aria-label', t('now.app_details', 'Details of {name}', { name: label }));
      row.addEventListener('click', () =>
        import('./container-modal.js').then((m) => m.openContainerInspector(c.id, c.name)).catch(() => {})
      );
      li.append(row);
    }
    list.append(li);
  }
  box.append(list);
  return box;
}

/** "Load (1, 5, 15 min): 0.52 · 0.48 · 0.40" in the reader's numbers; moved from Hardware (Hardware 3). */
export function loadLine(stats) {
  const l = stats && stats.cpu && stats.cpu.load_avg;
  if (!Array.isArray(l) || !l.length) return '';
  return t('now.load', 'Load (1, 5, 15 min): {load}', {
    load: l.map((v) => formatFixed(Number(v) || 0, 2)).join(' · '),
  });
}

const _lastSig = new WeakMap();

function jobsSig(jobs) {
  if (!Array.isArray(jobs) || !jobs.length) return '';
  return jobs
    .map(
      (j) =>
        `${j.id || ''}:${j.status || ''}:${j.percent ?? ''}:${j.title_id || j.title || ''}:${j.title_params ? JSON.stringify(j.title_params) : ''}:${j.detail || ''}`
    )
    .join(';');
}

function isRightNowVisible(m) {
  if (!m || !m.isConnected || m.hidden) return false;
  const overlay = document.getElementById('management-modal-overlay');
  if (overlay) {
    if (
      !overlay.classList.contains('open') ||
      overlay.classList.contains('window-minimized') ||
      overlay.style.display === 'none'
    ) {
      return false;
    }
  }
  const detail = m.closest('#management-detail-container');
  if (detail && /** @type {HTMLElement} */ (detail).style.display === 'none') return false;
  const sec = m.closest('#mgmt-sec-activity, .mgmt-detail-card');
  if (sec && (/** @type {HTMLElement} */ (sec).hidden || /** @type {HTMLElement} */ (sec).style.display === 'none')) {
    return false;
  }
  const pane = m.closest('.mgmt-tab-pane, [role="tabpanel"]');
  if (
    pane &&
    (/** @type {HTMLElement} */ (pane).hidden || /** @type {HTMLElement} */ (pane).style.display === 'none')
  ) {
    return false;
  }
  return true;
}

export function renderRightNow(mount = document.getElementById('right-now'), stats = state.latestStats, jobs = _jobs) {
  if (!mount) return false;
  const busy = (Number(stats && stats.cpu && stats.cpu.util) || 0) >= BUSY_PCT;
  const sentences = rightNowSentences(stats).join(' ');
  const tiles = rightNowTiles(stats);
  const apps = topApps(stats && stats.docker);
  const cores = coresOf(stats);
  const jSig = jobsSig(jobs);
  const aSig = apps.map((c) => `${c.id || c.name}:${c.cpu_pct ?? ''}:${c.mem_used ?? ''}:${c.image || ''}`).join(';');
  const tSig = tiles.map((n) => `${n.className}|${n.title}|${n.textContent}`).join('||');
  const sig = `${busy ? 1 : 0}#${sentences}#${tSig}#${jSig}#${aSig}#${cores}#${_catalogNames ? _catalogNames.size : 0}`;
  if (mount.childElementCount > 0 && _lastSig.get(mount) === sig) {
    mount.hidden = false;
    return true;
  }
  _lastSig.set(mount, sig);

  const head = el('p', `right-now-line${busy ? ' is-busy' : ''}`);
  head.append(el('span', 'right-now-dot'), el('span', '', sentences));
  head.firstElementChild?.setAttribute('aria-hidden', 'true');
  const parts = [head];
  if (tiles.length) {
    const grid = el('div', 'right-now-tiles');
    grid.append(...tiles);
    parts.push(grid);
  }
  const panels = [];
  if (jobs && jobs.length) panels.push(jobsBlock(jobs));
  if (apps.length) panels.push(appsBlock(apps, cores));
  if (!_catalogAsked && managesApps() && apps.some((c) => c.kiboto_app)) {
    loadCatalogNames()
      .then(() => mount.isConnected && renderRightNow(mount, state.latestStats || stats, _jobs))
      .catch(() => {});
  }
  if (panels.length) {
    const cols = el('div', 'right-now-cols');
    cols.append(...panels);
    parts.push(cols);
  }
  mount.replaceChildren(...parts);
  mount.hidden = false;
  return true;
}

let _listening = false;

/** Draws Right now and keeps it current while it is on screen. */
export function installRightNow(mount = document.getElementById('right-now')) {
  if (!mount) return false;
  renderRightNow(mount, state.latestStats, _jobs);
  _jobsAt = 0;
  const prevJobsSig = jobsSig(_jobs);
  refreshJobs()
    .then((jobs) => {
      if (jobsSig(jobs) !== prevJobsSig && mount.isConnected) {
        renderRightNow(mount, state.latestStats, jobs);
      }
    })
    .catch(() => {});
  if (!_listening) {
    _listening = true;
    KibotoEventBus.on('stats:updated', (stats) => {
      const m = document.getElementById('right-now');
      if (!isRightNowVisible(m)) return;
      const beforeSig = jobsSig(_jobs);
      renderRightNow(m, stats, _jobs);
      refreshJobs()
        .then((jobs) => {
          if (jobsSig(jobs) !== beforeSig && isRightNowVisible(m)) {
            renderRightNow(m, state.latestStats || stats, jobs);
          }
        })
        .catch(() => {});
    });
  }
  return true;
}
