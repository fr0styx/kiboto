/**
 * Settings › Storage as one page (setcv-a, the SettingsPage board): a summary line, the pools with
 * their bars, links to the places that hold the rest (faster and slower drives, cloud drives,
 * encryption and the recovery key, the drive bays), the two settings that keep drives well (drive
 * sleep and the monthly health check: their own cards, drive-sleep-card.js and protection.js) and
 * Erase a pool, which runs the existing erase (typed name, then the password; storage:admin).
 *
 * Everything is read from what the old page read: the pools list, the status answer and the live
 * readings (state.latestStats), all from memory, so opening this page never wakes a sleeping drive.
 * Not imported by the first load.
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatBytes, formatPercent } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { canOpen, currentUser, hasScope } from '../../route-access.js';
import { state } from '../../state.js';
import { showConfirmToast, showToast } from '../../toast.js';
import { savingsLine } from '../pool-savings.js';
import { driveCounts, markStorage } from './status-box.js';

const el = (root, id) => (/** @type {HTMLElement | null} */ (root.getElementById ? root.getElementById(id) : null));
const chassis = () => import('../chassis-visualizer.js');

/** The person's rights, read the way the routes check them. */
const may = (scope, user = currentUser()) => Boolean(user) && hasScope(user.scopes, scope);

/** A pool's name as the other pages say it ("Primary Storage Pool" is the main pool). */
export const poolTitle = (p) =>
  p?.name === 'Primary Storage Pool'
    ? t('storage.main_pool_name', 'Main storage pool')
    : String(p?.name || p?.id || '');

/** The drives of a pool that hold its data (the boot drive is not one). */
const dataDrives = (p) => (Array.isArray(p?.members) ? p.members : []).filter((m) => m?.role !== 'boot');

/** "Hard drives: 4 · mirror": what the pool is made of. */
export function poolKind(p) {
  const drives = dataDrives(p);
  const hdd = drives.filter((m) => m.rotational !== false).length;
  const ssd = drives.length - hdd;
  return [
    hdd ? t('setcv.pool_hdd', 'Hard drives: {n}', { n: hdd }) : '',
    ssd ? t('setcv.pool_ssd', 'SSDs: {n}', { n: ssd }) : '',
    String(p?.fs_profile || '').replace(/_/g, ' '),
  ]
    .filter(Boolean)
    .join(' · ');
}

/** [line, tone] under a pool's bar: how full it is and how it stands, said from its own reading. */
export function poolState(p) {
  const free = t('setcv.pool_free', '{free} free of {total}', {
    free: formatBytes(p?.free_bytes),
    total: formatBytes(p?.total_bytes),
  });
  const drives = dataDrives(p);
  const status = String(p?.status || '').toUpperCase();
  if (p?.locked) return [`${t('setcv.pool_locked', 'Locked')} · ${free}`, 'idle'];
  if (status === 'DEGRADED' || drives.some((m) => ['DISABLED', 'MISSING'].includes(String(m.status).toUpperCase())))
    return [`${free} · ${t('setcv.pool_look', 'needs a look')}`, 'warn'];
  if (drives.length && drives.every((m) => m.spundown || String(m.status).toUpperCase() === 'STANDBY'))
    return [`${t('setcv.pool_asleep', 'Asleep')} · ${free}`, 'idle'];
  return [`${free} · ${t('setcv.pool_ok', 'healthy')}`, 'ok'];
}

/** The page's summary: "62 % used · 3.1 TB free · 6 drives, 1 to check · 4 asleep now". */
export function summaryLine(pools, summary, stats = state.latestStats) {
  const list = Array.isArray(pools) ? pools : [];
  const total = list.reduce((n, p) => n + (Number(p.total_bytes) || 0), 0);
  const used = list.reduce((n, p) => n + (Number(p.used_bytes) || 0), 0);
  const free = list.reduce((n, p) => n + (Number(p.free_bytes) || 0), 0);
  const disks = Array.isArray(stats?.disks) ? stats.disks : [];
  const counts = driveCounts(summary);
  const check = counts ? counts.look + counts.unread : 0;
  const asleep = disks.filter((d) => d.standby).length;
  const drives = disks.length
    ? [
        t('ov.tile_drives', '{count, plural, one {# drive} other {# drives}}', { count: disks.length }),
        check ? t('setcv.n_to_check', '{n} to check', { n: check }) : '',
      ]
        .filter(Boolean)
        .join(', ')
    : '';
  return [
    total ? t('setcv.used', '{pct} used', { pct: formatPercent((used / total) * 100) }) : '',
    total ? t('chassis.free', '{size} free', { size: formatBytes(free) }) : '',
    drives,
    asleep ? t('setcv.n_asleep', '{n} asleep now', { n: asleep }) : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

/** One pool's row: icon, name, what it is made of, the bar and its state; it opens the pool's details. */
function poolRow(p) {
  const li = document.createElement('li');
  const row = document.createElement('button');
  row.type = 'button';
  row.className = 'sth-pool';
  row.dataset.sthOpen = 'settings/storage/drives';
  const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  icon.setAttribute('class', 'sth-pool-ic');
  icon.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', '#i-storage');
  icon.append(use);
  const text = document.createElement('span');
  text.className = 'sth-pool-text';
  const head = document.createElement('span');
  head.className = 'sth-pool-head';
  const name = document.createElement('strong');
  name.textContent = poolTitle(p);
  const kind = document.createElement('span');
  kind.className = 'sth-muted';
  kind.textContent = poolKind(p);
  head.append(name, kind);
  const pct = Math.max(0, Math.min(100, Number(p.used_pct) || 0));
  const bar = document.createElement('span');
  bar.className = 'sth-bar';
  bar.setAttribute('role', 'img');
  bar.setAttribute('aria-label', t('setcv.used', '{pct} used', { pct: formatPercent(pct) }));
  const fill = document.createElement('span');
  fill.style.width = `${pct}%`;
  bar.append(fill);
  const [line, tone] = poolState(p);
  bar.dataset.tone = tone;
  const said = document.createElement('span');
  said.className = 'sth-pool-state';
  said.dataset.tone = tone;
  said.textContent = line;
  text.append(head, bar, said);
  const saves = savingsLine(p); // what compression saves, where the pool's filesystem says (later-compression)
  if (saves) {
    const more = document.createElement('span');
    more.className = 'sth-muted sth-pool-saves';
    more.textContent = saves;
    text.append(more);
  }
  const chev = document.createElement('span');
  chev.className = 'sth-chev';
  chev.setAttribute('aria-hidden', 'true');
  row.append(icon, text, chev);
  li.append(row);
  return li;
}

/** Pools, with Add a pool… and Look for pools where this machine can. */
export function drawPools(root, data, platform) {
  const list = el(root, 'sth-pools');
  if (!list) return 0;
  const pools = Array.isArray(data?.pools) ? data.pools : [];
  if (!pools.length) {
    const none = document.createElement('li');
    none.className = 'sth-empty';
    none.textContent = t('chassis.no_pools', 'No storage pool was found here.');
    list.replaceChildren(none);
  } else list.replaceChildren(...pools.map(poolRow));
  const add = el(root, 'sth-add-pool');
  if (add) add.hidden = !(platform?.capabilities?.can_create_pools && may('storage:admin'));
  const look = el(root, 'sth-look');
  if (look) look.hidden = !(platform?.can_look_for_pools && may('storage:admin'));
  return pools.length;
}

/** The lines of "More on this page" that the pools answer: which pools are encrypted. */
export function encryptionLine(pools) {
  const locked = (pools || []).filter((p) => p.encrypted).map(poolTitle);
  return locked.length
    ? t('setcv.enc_pools', 'Encrypted: {pools}', { pools: locked.join(', ') })
    : t('setcv.enc_none', 'No pool is encrypted');
}

/** Erase a pool: shown to whoever may erase, with a list when more than one pool can be erased. */
export function drawErase(root, pools) {
  const box = el(root, 'sth-erase');
  if (!box) return [];
  const can = (pools || []).filter((p) => p.erasable && !p.read_only);
  box.hidden = !can.length || !may('storage:admin');
  const pick = /** @type {HTMLSelectElement | null} */ (el(root, 'sth-erase-pool'));
  if (pick) {
    pick.replaceChildren(
      ...can.map((p) => {
        const o = document.createElement('option');
        o.value = p.id;
        o.textContent = poolTitle(p);
        return o;
      })
    );
    pick.hidden = can.length < 2;
  }
  return can.map((p) => p.id);
}

/** What the page's links open: an address of Settings, or a place inside a page. */
function openLink(target) {
  const w = /** @type {any} */ (window);
  const [page, spot] = String(target || '').split('#');
  if (page === 'drive-health') {
    KibotoEventBus.emit('modal:smart:open', null);
    return;
  }
  w.openManagementSection?.(page);
  // a card on that page: brought into view once the page has drawn it
  if (spot) setTimeout(() => document.getElementById(spot)?.scrollIntoView?.({ block: 'start' }), 300);
}

/**
 * Back to defaults: drive sleep off and each pool's monthly check as it came (on for pools of SSDs
 * only, off where it would wake hard drives), after a question. Only what this person may change.
 */
export async function backToDefaults(pools, jobs, ask = askDefaults, when = null) {
  if (!(await ask())) return false;
  const done = [];
  if (may('system:power')) done.push(api.put('/api/system/drive-sleep', { minutes: 0 }));
  if (may('storage:admin'))
    for (const j of (jobs || []).filter((x) => x.kind === 'scrub' && (x.status === 'off' || x.enabled))) {
      const pool = (pools || []).find((p) => p.id === j.id);
      const ssd = Boolean(pool) && dataDrives(pool).length > 0 && dataDrives(pool).every((m) => m.rotational === false);
      if (Boolean(j.enabled) !== ssd)
        done.push(api.put(`/api/protection/scrub/${encodeURIComponent(j.id)}`, { enabled: ssd }));
    }
  // and when the checks run, as it came (setcv-b): 30 days after the last check, at three at night
  if (may('storage:admin') && when && (when.day !== 'rolling' || when.hour !== 3))
    done.push(api.put('/api/protection/scrub-schedule', { day: 'rolling', hour: 3 }));
  const res = await Promise.allSettled(done);
  const failed = res.find((r) => r.status === 'rejected');
  if (failed)
    showToast(
      t('prot.save_failed', 'Could not change it: {error}', {
        error: /** @type {any} */ (failed).reason?.message || '',
      }),
      'error'
    );
  return !failed;
}

function askDefaults() {
  return new Promise((resolve) =>
    showConfirmToast(
      t('setcv.defaults', 'Back to defaults'),
      t(
        'setcv.defaults_ask',
        'Drives no longer go to sleep, and the monthly check runs only on pools of SSDs. Nothing on the drives changes.'
      ),
      () => resolve(true),
      () => resolve(false)
    )
  );
}

/** A link of "More on this page": its name, a line under it, and where it goes. */
const link = (open, name, line, lineId = '') =>
  html`<button type="button" class="sth-link" data-sth-open="${open}"><span class="sth-link-text"><strong>${name}</strong><span class="sth-muted"${lineId ? html` id="${lineId}"` : ''}>${line}</span></span><span class="sth-chev" aria-hidden="true"></span></button>`;

/** The page's frame: its head, Pools, More on this page and Erase a pool (the markup holds only the mounts). */
export function drawFrame(root = document) {
  const head = el(root, 'sth-head');
  const main = el(root, 'sth-main-mount');
  if (!head || !main || main.childElementCount) return false;
  head.innerHTML = String(html`<div class="sth-head-text">
      <button type="button" class="sth-crumb" data-sth-open="settings/overview">${t('mgmt.title', 'Settings')}</button>
      <h2 class="sth-title">${t('mgmt.sidebar_storage', 'Storage')}</h2>
      <p class="sth-line" id="sth-line" aria-live="polite"></p>
    </div>
    <div class="sth-head-acts">
      <span class="sth-saves">${t('setc.saves_now', 'Changes save at once.')}</span>
      <button type="button" class="btn-pill-toggle" id="sth-defaults" hidden>${t('setcv.defaults', 'Back to defaults')}</button>
    </div>`);
  main.innerHTML = String(html`<section class="sth-part" aria-labelledby="sth-pools-h">
      <h3 class="sth-h" id="sth-pools-h">${t('mgmt.topo_title', 'Pools')}</h3>
      <div class="sth-box">
        <ul class="sth-pools" id="sth-pools"></ul>
        <div class="sth-pool-acts">
          <button type="button" class="btn-pill-toggle" id="sth-add-pool" hidden><span aria-hidden="true">+ </span>${t('setcv.add_pool', 'Add a pool…')}</button>
          <button type="button" class="btn-pill-toggle is-ghost" id="sth-look" hidden>${t('setcv.look_pools', 'Look for pools')}</button>
        </div>
        <div id="sth-zfs" hidden></div>
        <div id="sth-found"></div>
      </div>
    </section>
    <section class="sth-part" aria-labelledby="sth-more-h">
      <h3 class="sth-h" id="sth-more-h">${t('setcv.more_here', 'More on this page')}</h3>
      <div class="sth-box sth-links">
        ${link('settings/storage/care#tiering-card', t('setcv.tiering', 'Faster and slower drives'), t('setcv.tiering_line', 'Old files can move to the slower drives by themselves'))}
        ${link('settings/storage/cloud', t('mgmt.subtab_remotes', 'Cloud drives'), t('setcv.cloud_line', 'Cloud storage you connect opens in Files'))}
        ${link('settings/storage/care#recovery-key-card', t('setcv.encryption', 'Encryption and recovery key'), '', 'sth-enc-line')}
        <details class="sth-more">
          <summary><span class="sth-link-text"><strong>${t('setcv.more_options', 'More options')}</strong><span class="sth-muted">${t('setcv.more_options_line', 'Drive bays, pool details and tools for experts')}</span></span></summary>
          <div class="sth-more-acts">
            <button type="button" class="btn-pill-toggle" data-sth-open="settings/storage/drives">${t('setb.page_drives', 'Drives and pools')}</button>
            <button type="button" class="btn-pill-toggle" id="sth-health" data-sth-open="drive-health">${t('setx.t_drives_act', 'Open Drive health')}</button>
          </div>
          <section class="sth-erase" id="sth-erase" aria-labelledby="sth-erase-h" hidden>
            <svg class="sth-erase-ic" aria-hidden="true"><use href="#i-trash"/></svg>
            <span class="sth-link-text"><strong id="sth-erase-h">${t('setcv.erase', 'Erase a pool')}</strong><span class="sth-muted">${t('setcv.erase_line', 'Deletes every file on it and frees its drives. Can’t be undone.')}</span></span>
            <select id="sth-erase-pool" class="tz-select-input" aria-labelledby="sth-erase-h" hidden></select>
            <button type="button" class="btn-pill-toggle is-danger" id="sth-erase-btn">${t('setcv.erase_btn', 'Erase a pool…')}</button>
          </section>
        </details>
      </div>
    </section>`);
  const health = el(root, 'sth-health');
  if (health) health.hidden = !canOpen('drives', currentUser());
  return true;
}

let _pools = /** @type {any[]} */ ([]);
let _jobs = /** @type {any[]} */ ([]);
let _when = /** @type {any} */ (null);

function wire(root) {
  const pane = el(root, 'mgmt-pane-storage-home');
  if (!pane || pane.dataset.wired) return;
  pane.dataset.wired = '1';
  pane.addEventListener('click', (e) => {
    const target = /** @type {Element} */ (e.target);
    const link = /** @type {HTMLElement | null} */ (target.closest('[data-sth-open]'));
    if (link) {
      openLink(link.dataset.sthOpen);
      return;
    }
    if (target.closest('#sth-add-pool'))
      chassis()
        .then((m) => m.openCreateStoragePoolModal(() => renderStorageHome(root)))
        .catch(() => {});
    const look = /** @type {HTMLButtonElement | null} */ (target.closest('#sth-look'));
    if (look)
      chassis()
        .then((m) => m.lookForPools(el(root, 'sth-found'), look))
        .catch(() => {});
    if (target.closest('#sth-erase-btn')) {
      const pick = /** @type {HTMLSelectElement | null} */ (el(root, 'sth-erase-pool'));
      const id = pick?.value || '';
      if (id)
        chassis()
          .then((m) => m.erasePool(id, () => renderStorageHome(root)))
          .catch(() => {});
    }
    if (target.closest('#sth-defaults'))
      backToDefaults(_pools, _jobs, undefined, _when).then((changed) => {
        if (!changed) return;
        renderStorageHome(root);
        import('./protection.js').then((m) => m.renderScrubCard()).catch(() => {}); // its switches and When
      });
  });
}

/** Draws the page; resolves the pools it drew. */
export async function renderStorageHome(root = document) {
  if (!el(root, 'mgmt-pane-storage-home')) return null;
  drawFrame(root);
  wire(root);
  const [poolsRes, platformRes, summaryRes, jobsRes] = await Promise.allSettled([
    api.get('/api/storage/pools'),
    api.get('/api/storage/platform'),
    api.get('/api/system/status-summary'),
    api.get('/api/protection/jobs'),
  ]);
  const data = poolsRes.status === 'fulfilled' ? poolsRes.value : null;
  const summary = summaryRes.status === 'fulfilled' ? summaryRes.value : null;
  _pools = Array.isArray(data?.pools) ? data.pools : [];
  _jobs = jobsRes.status === 'fulfilled' ? jobsRes.value?.jobs || [] : [];
  _when = jobsRes.status === 'fulfilled' ? jobsRes.value?.scrub_when || null : null;
  const line = el(root, 'sth-line');
  if (line) line.textContent = summaryLine(_pools, summary);
  if (data) drawPools(root, data, platformRes.status === 'fulfilled' ? platformRes.value : null);
  else {
    const list = el(root, 'sth-pools');
    if (list) list.textContent = t('chassis.pools_failed', 'The storage pools could not be read.');
  }
  const enc = el(root, 'sth-enc-line');
  if (enc) enc.textContent = encryptionLine(_pools);
  drawErase(root, _pools);
  const defaults = el(root, 'sth-defaults');
  if (defaults) defaults.hidden = !(may('system:power') || may('storage:admin'));
  markStorage(summary, root);
  // ZFS pools that wait for ZFS, as restored settings bring them (ADR 0027): added from here
  if (may('storage:admin'))
    import('../zfs-add.js')
      .then((m) => m.drawWaiting(el(root, 'sth-zfs'), { then: () => renderStorageHome(root) }))
      .catch(() => {});
  // media pools (mkt-v2): in the list, each opening only its own page (no erase or grow there)
  if (data)
    await import('../media-pools.js')
      .then((m) => m.drawMediaRows(root, { admin: may('storage:admin'), changed: () => renderStorageHome(root) }))
      .catch(() => []);
  return _pools;
}
