/**
 * The Overview after its status box (SET-20, Overview 5; setui-a): the lines of the Storage, Apps,
 * Backup and Hardware & power rows of its group list, each read from what the page already has (the
 * live readings and the copies answer, so no drive wakes), the rest of the page (settings-home.js),
 * then Getting started for whoever sets the NAS up.
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatDateTime } from '../../format.js';
import { t } from '../../i18n.js';
import { state } from '../../state.js';
import { coolingLine } from '../hw-status.js';
import { drawRows, renderHome } from './settings-home.js';
import { driveCounts, drivesLook, drivesUnread } from './status-box.js';

const HEALTHY = new Set(['', 'ok', 'passed', 'healthy', 'good', 'standby']);
const STOPPED = new Set(['exited', 'dead']);

/** @type {{ look: number, unread: number } | null} */
let _driveIssues = null; // the status box's verdict on the drives (driveCounts); null until it answered

/** The server's verdict on the drives: how many need a look and how many couldn't be read. */
export function driveIssues(summary) {
  return driveCounts(summary);
}

/** "1.2 TB of 4 TB used · 3 drives, all healthy", what needs a look, or what couldn't be read. The
 *  words come from the status answer only, so this line, the Overview's list and the Storage page
 *  say the same (drivewords-1); "healthy" is claimed only when the answer is in and no live
 *  reading disagrees. */
export function storageLine(stats, issues = _driveIssues) {
  const used = stats?.storage?.used
    ? t('ov.tile_used', '{used} of {total} used', { used: stats.storage.used, total: stats.storage.total })
    : '';
  const disks = Array.isArray(stats?.disks) ? stats.disks : [];
  const calm = disks.every((d) => HEALTHY.has(String(d.health || '').toLowerCase()));
  const said = [issues?.look ? drivesLook(issues.look) : '', issues?.unread ? drivesUnread(issues.unread) : ''];
  let health = said.filter(Boolean).join(' · ');
  if (!health && disks.length)
    health =
      issues && calm
        ? t('ov.tile_drives_ok', '{count, plural, one {# drive, healthy} other {# drives, all healthy}}', {
            count: disks.length,
          })
        : t('ov.tile_drives', '{count, plural, one {# drive} other {# drives}}', { count: disks.length });
  return [used, health].filter(Boolean).join(' · ');
}

/** "5 apps, 4 running · 1 stopped". */
export function appsLine(stats) {
  if (!Array.isArray(stats?.docker)) return '';
  const apps = stats.docker.filter((c) => !/^kiboto/.test(String(c.name || '')));
  const running = apps.filter((c) => c.state === 'running').length;
  const stopped = apps.filter((c) => STOPPED.has(c.state)).length;
  const line = t('ov.tile_apps', '{count, plural, one {# app} other {# apps}}, {running} running', {
    count: apps.length,
    running,
  });
  return stopped ? `${line} · ${t('ov.tile_apps_stopped', '{count} stopped', { count: stopped })}` : line;
}

/** When the newest copy outside the NAS was made, from the status box's own answer. */
export function backupLine(p) {
  if (!p || !p.level) return '';
  if (p.level === 'none') return t('ov.tile_backup_none', 'No copy outside this NAS yet');
  if (!p.last_good) return t('ov.tile_backup_some', 'Copies outside this NAS');
  return t('ov.tile_backup_when', 'Newest copy outside: {when}', { when: formatDateTime(p.last_good * 1000) });
}

function setLine(root, id, text) {
  const el = root.getElementById(id);
  if (el && text) el.textContent = text;
}

export function updateHubTiles(stats, root = document) {
  if (!stats) return;
  setLine(root, 'mgmt-hub-storage-line', storageLine(stats));
  setLine(root, 'mgmt-hub-apps-line', appsLine(stats));
  setLine(root, 'mgmt-hub-cooling-line', coolingLine(stats)); // Hardware & power's line, where Kiboto drives the fans
}

let _listening = false;
/** Fills the Storage and Apps tiles now and with every live reading after. */
export function installHubTiles(root = document) {
  drawRows(root); // the rows whose lines these are (setui-a)
  updateHubTiles(state.lastStats, root);
  if (_listening) return;
  _listening = true;
  KibotoEventBus.on('stats:updated', (stats) => updateHubTiles(stats, root));
}

/** Getting started on the Overview is for whoever sets the NAS up (overview decision 5). */
export function setsUp(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && user.scopes) || [];
  return !user || ['*', 'system:*', 'system:config'].some((x) => scopes.includes(x));
}

/** The Backup row's line, the Overview's tiles and lists (setui-a) and Getting started, after the
 *  status box has its answer. */
export async function renderHubExtras(root, protection, summary = null, watching = null) {
  setLine(root, 'mgmt-hub-backup-line', backupLine(protection));
  _driveIssues = driveIssues(summary);
  updateHubTiles(state.lastStats, root);
  Promise.resolve(watching)
    .then((watch) => renderHome(root, { summary, protection, watch }))
    .catch(() => {});
  const box = root.getElementById('mgmt-hub-getting-started');
  if (!box) return;
  let data = null;
  if (setsUp()) data = await api.get('/api/setup/checklist').catch(() => null);
  const checklistHtml = /** @type {any} */ (window).gettingStartedHtml; // set by getting-started.js (first load)
  if (!data || data.complete || !(data.items || []).length || typeof checklistHtml !== 'function') {
    box.hidden = true;
    return;
  }
  box.innerHTML = checklistHtml(data).replace('id="gs-heading"', 'id="gs-hub-heading"');
  box.querySelector('[data-gs-hide]')?.remove(); // hidden on the desktop is not hidden here
  box.hidden = false;
  if (!box.dataset.wired) {
    box.dataset.wired = '1';
    box.addEventListener('click', (e) => {
      const open = /** @type {HTMLElement | null} */ (/** @type {Element} */ (e.target).closest('[data-gs-open]'));
      if (open) /** @type {any} */ (window).openManagementSection?.(open.dataset.gsOpen);
    });
  }
}
