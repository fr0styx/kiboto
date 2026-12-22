/**
 * The installs under way in this page (appui-a): the install dialog (management/docker.js) writes
 * each step here, and App Center's cards and app page read it, so an install's progress is still
 * shown after its dialog was closed and App Center was opened again. Only lazy code imports this.
 */
import { KibotoEventBus } from '../event-bus.js';
import { t } from '../i18n.js';

/** @typedef {{ id: string, name: string, percent: number, done: boolean, ok: boolean, url: string }} AppInstall */

/** @type {Map<string, AppInstall>} */
const _installs = new Map();

/** What is known of the install of one catalog app, or null. */
export function installOf(id) {
  return _installs.get(String(id || '')) || null;
}

/** The install still running, if any (one at a time: the dialog shows one). */
export function runningInstall() {
  for (const job of _installs.values()) if (!job.done) return job;
  return null;
}

/**
 * Notes a step of an install and tells App Center ('apps:install').
 * @param {string} id the catalog app
 * @param {Partial<AppInstall>} step
 */
export function noteInstall(id, step) {
  const key = String(id || '');
  if (!key) return null;
  const was = _installs.get(key) || { id: key, name: key, percent: 0, done: false, ok: false, url: '' };
  const job = { ...was, ...step, id: key };
  job.percent = Math.max(0, Math.min(100, Math.round(Number(job.percent) || 0)));
  _installs.set(key, job);
  KibotoEventBus.emit('apps:install', job);
  return job;
}

/** Forgets every install (tests). */
export function _resetInstallsForTesting() {
  _installs.clear();
}

/** An older server may report success even though its inspection saw no running container. */
export function unconfirmedStart(data, app) {
  if (data.step !== 'success' || data.is_running !== false) return '';
  return t('install.unverified', '{app} is installed. Kiboto could not confirm that it started. Check app health.', {
    app,
  });
}

/** Docker starting a container and the app passing its own check are distinct facts. */
export function installCheckText(details) {
  const ov = details?.overview;
  const health = details?.condition?.health?.status;
  if (!ov?.state || ov.state === 'unknown')
    return t('catalog.unconfirmed', 'Could not confirm the app status. Try again.');
  if (ov.state !== 'running' || !ov.running || ov.paused || ov.restarting || health === 'unhealthy')
    return t('catalog.check_logs', 'The app stopped or needs attention. Check its logs in Apps.');
  if (health === 'starting') return t('catalog.starting', 'Still starting. Check again shortly.');
  if (health === 'healthy') return t('catalog.passed', 'Running. The app passed its own health check.');
  if (details.condition?.health == null)
    return t('catalog.no_check', 'Running without a health check. Test the app before sharing it.');
  return t('catalog.unconfirmed', 'Could not confirm the app status. Try again.');
}

/** The colour of the answer's dot: 'ok', 'warn' (still starting, or not checked by the app), 'crit'
 *  (stopped or unhealthy) or 'muted' (not known). */
export function installCheckLook(details) {
  const ov = details?.overview;
  const health = details?.condition?.health?.status;
  if (!ov?.state || ov.state === 'unknown') return 'muted';
  if (ov.state !== 'running' || !ov.running || ov.paused || ov.restarting || health === 'unhealthy') return 'crit';
  if (health === 'healthy') return 'ok';
  return 'warn';
}

/** Ask for this installation by id. A late reply must never describe a subsequent install. */
export function bindInstallCheck(box, id, get) {
  const button = box?.querySelector('[data-install-check]');
  const status = box?.querySelector('#adm-success-msg');
  if (!button || !status) return;
  button.hidden = !id;
  button.disabled = false;
  status.textContent = t('catalog.not_checked', 'Health has not been checked yet.');
  status.dataset.look = 'muted';
  const check = async () => {
    button.disabled = true;
    status.textContent = t('ui.checking', 'Checking…');
    let details;
    try {
      details = await get(`/api/docker/containers/${encodeURIComponent(id)}/details`);
    } catch {
      details = null;
    }
    if (button.onclick !== check) return;
    status.textContent = installCheckText(details);
    status.dataset.look = installCheckLook(details);
    button.disabled = false;
  };
  button.onclick = check;
}
