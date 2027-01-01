/**
 * The Overview after its status box (SET-20, Overview 5; setui-a): the lines of the Storage, Apps,
 * Backup, Network and Hardware & power cards of its group list, each read from what the page already
 * has (the live readings and the copies answer, so no drive wakes), then the rest of the page
 * (settings-home.js). Getting started left the Overview (setcv-a): System › Restart or shut down
 * and the desktop open it.
 */
import { upsDescription, upsPresentation } from '../../ups-reading.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatDateTime, formatPercent } from '../../format.js';
import { t } from '../../i18n.js';
import { state } from '../../state.js';
import { coolingLine } from '../hw-status.js';
import { drawRows, networkLine, primeHome, renderHome } from './settings-home.js';
import { awaitingFirstCopy, driveCounts, drivesLook, drivesUnread, noConfirmedCopy } from './status-box.js';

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
  if (p.level === 'none') return t('ov.tile_backup_none', 'No copy outside this Kiboto yet');
  if (awaitingFirstCopy(p)) return noConfirmedCopy();
  if (!p.last_good) return t('ov.tile_backup_some', 'Copies outside this Kiboto');
  return t('ov.tile_backup_when', 'Newest copy outside: {when}', { when: formatDateTime(p.last_good * 1000) });
}

/** "UPS 100 % · Quiet · 34 °C": the UPS's charge and, where Kiboto drives the fans, how they run. */
export function hardwareLine(stats) {
  const reading = upsPresentation(stats?.ups);
  const { charge: pct, source, state: mode } = reading;
  const label = source === 'battery' && mode !== source ? upsDescription(reading) : reading.label;
  return [
    pct != null ? t('setcv.ups_pct', 'UPS {pct}', { pct: formatPercent(pct) }) : '',
    ['none', 'mains'].includes(mode) ? '' : label,
    coolingLine(stats),
  ]
    .filter(Boolean)
    .join(' · ');
}

function setLine(root, id, text) {
  const el = root.getElementById(id);
  if (el && text) el.textContent = text;
}

export function updateHubTiles(stats, root = document) {
  if (!stats) return;
  setLine(root, 'mgmt-hub-storage-line', storageLine(stats));
  setLine(root, 'mgmt-hub-apps-line', appsLine(stats));
  setLine(root, 'mgmt-hub-cooling-line', hardwareLine(stats)); // Hardware & power's line
  setLine(root, 'mgmt-home-line-network', networkLine(stats));
}

function isManagementVisible(root = document) {
  const overlay = root.getElementById ? root.getElementById('management-modal-overlay') : null;
  if (!overlay) return true;
  return (
    overlay.classList.contains('open') &&
    !overlay.classList.contains('window-minimized') &&
    overlay.style.display !== 'none'
  );
}

let _listening = false;
/** Fills the Storage and Apps tiles now and with every live reading after. */
export function installHubTiles(root = document) {
  primeHome(root); // paint account, tile placeholders and rows immediately (0 CLS)
  updateHubTiles(state.latestStats, root);
  if (_listening) return;
  _listening = true;
  KibotoEventBus.on('stats:updated', (stats) => {
    if (!isManagementVisible(root)) return;
    updateHubTiles(stats, root);
  });
  KibotoEventBus.on('window:state-changed', (d) => {
    if (d?.id === 'management' && d?.action === 'restore' && state.latestStats) {
      updateHubTiles(state.latestStats, root);
    }
  });
}

/** The Backup row's line and the Overview's tiles and lists (setui-a), after the status box has its answer. */
export async function renderHubExtras(root, protection, summary = null, watching = null, current = () => true) {
  drawRows(root); // the lines' rows, if the Overview's first answer came before them
  const backup = root.getElementById('mgmt-hub-backup-line');
  if (backup) backup.textContent = backupLine(protection);
  const storage = root.getElementById('mgmt-hub-storage-line');
  if (storage && !driveIssues(summary)) storage.textContent = '';
  _driveIssues = driveIssues(summary);
  updateHubTiles(state.latestStats, root);
  await Promise.resolve(watching)
    .then((watch) => current() && renderHome(root, { summary, protection, watch }))
    .catch(() => {});
}
