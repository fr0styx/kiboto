/**
 * Mission Control's Overview leads with what needs attention (UX-1). Nothing in Settings hides behind
 * a switch any more (setui-a): "Show advanced tools" and its sidebar group are gone.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { formatBytes } from '../../format.js';
import { loadTexts, t } from '../../i18n.js';
import { ROUTES } from '../../router.js';
import { announceChange } from '../../a11y.js';
import { canOpen, currentUser, hasScope } from '../../route-access.js';
import { driveCounts, markStorage, setListShown, statusBoxHtml, statusSaid, statusState } from './status-box.js';

export { setListShown };

await loadTexts('mgmtover');

const MESSAGES = {
  drive_failing: () =>
    t('overview.drive_failing', 'Drive {subject} is failing. Copy what is on it elsewhere and replace it.'),
  drive_warning: () => t('overview.drive_warning', 'Drive {subject} shows early warning signs.'),
  drive_attention: () => t('overview.drive_attention', 'Drive {subject} needs attention: {detail}.'),
  drive_unreadable: () =>
    t(
      'overview.drive_unreadable',
      "Kiboto can't read drive {subject}, so it can't say how it is. Check its cable and power."
    ),
  storage_full: () => t('overview.storage_full', 'Storage is {subject} full.'),
  pool_degraded: (i) =>
    i.because === 'out_of_use'
      ? t(
          'overview.pool_degraded_out',
          'Storage pool {subject} is degraded because a drive was taken out of use: your data has less protection until the new one is in.'
        )
      : t('overview.pool_degraded', 'Storage pool {subject} is degraded: your data has less protection.'),
  drive_out_of_use: (i) =>
    t('overview.drive_out_of_use', '{place} is out of use since {detail}. Finish the replacement in Drive Health.', {
      place: i.bay == null ? i.subject : outPlace(i),
    }),
  pool_missing: () => t('overview.pool_missing', "Storage pool {subject} was not found: its files can't be reached."),
  disk_disabled: () => t('overview.disk_disabled', 'Disk {subject} is out of the pool. Replace or reconnect it.'),
  disk_errors: () => t('overview.disk_errors', 'Disk {subject} reports read or write errors.'),
  pool_full: () => t('overview.pool_full', 'Storage pool {subject} is {detail} full.'),
  locked_snapshots: () =>
    t(
      'overview.locked_snapshots',
      "Locked snapshots hold {detail} of {subject} until {until}. They can't be deleted before then."
    ),
  scrub_errors: () => t('overview.scrub_errors', 'The last check of {subject} found errors in the data.'),
  damaged_files: () =>
    t(
      'overview.damaged_files',
      'Damaged files in {subject} ({detail}): {files}. Restore them from a backup or a snapshot.'
    ),
  backup_overdue: () => t('overview.backup_overdue', 'Backup "{subject}" has not finished lately.'),
  snapshot_overdue: () => t('overview.snapshot_overdue', 'Snapshots of {subject} have not been taken lately.'),
  scrub_overdue: () => t('overview.scrub_overdue', '{subject} has not been checked for errors lately.'),
  service_stalled: () =>
    t(
      'overview.service_stalled',
      'The {subject} service has stopped responding. Restart Kiboto if it does not recover.'
    ),
  kit_not_saved: () =>
    t('overview.kit_not_saved', 'Recovery kit not saved for "{subject}": without it the backup cannot be read.'),
  writes_frozen: () => t('overview.writes_frozen', 'Changes to files are paused: something looked like ransomware.'),
  on_battery: () => t('overview.on_battery', 'The server is running on battery power.'),
  ups_silent: () =>
    t(
      'overview.ups_silent',
      'The UPS stopped answering during a power cut. Shut this Kiboto down by hand if the power stays off.'
    ),
  ups_unreadable: () => t('overview.ups_unreadable', 'A UPS was found, but Kiboto cannot read it.'),
  power_unverified: () => t('upx.unknown_policy', 'Automatic shutdown could not be verified.'),
  power_nobody: () => t('overview.power_nobody', 'Nothing can switch this Kiboto off when the UPS battery runs out.'),
  too_hot: (i) =>
    i && i.hot
      ? t(
          'overview.too_hot_what',
          'Too hot: {detail}. The fans run at full speed; check that nothing blocks the air around this Kiboto.'
        )
      : t('overview.too_hot', 'The server is too hot.'),
  default_password: () => t('overview.default_password', 'The first-time password is still in use.'),
  security_look: () => t('overview.security_look', 'The security check has findings to look at ({subject}).'),
  timezone_unset: () =>
    t(
      'overview.timezone_unset_clock',
      "The server's time zone isn't set, so nightly work (backups, checks, AI indexing) runs at night by London winter time (UTC), which may be daytime where you are."
    ),
};

// The background services by what they do (NUX-19); an unknown one keeps its name
const SERVICES = {
  BackupScheduler: () => t('overview.svc_backup_scheduler', 'backup schedule'),
  BackupWatch: () => t('overview.svc_backup_watch', 'backup check'),
  ButtonListener: () => t('overview.svc_buttons', 'front-panel buttons'),
  DataGuard: () => t('overview.svc_data_guard', 'settings check'),
  DockerProxy: () => t('overview.svc_docker_proxy', 'app connection'),
  FanWatchdog: () => t('overview.svc_fans', 'fan control'),
  LcdRenderer: () => t('overview.svc_lcd', 'front display'),
  PhotoThumbRedo: () => t('overview.svc_photo_thumbs', 'photo thumbnails'),
  PhotoVectors: () => t('overview.svc_photo_vectors', 'photo search'),
  RansomwareGuard: () => t('overview.svc_ransomware', 'ransomware guard'),
  SmartPoller: () => t('overview.svc_smart', 'drive health check'),
  StatsCollector: () => t('overview.svc_stats', 'system statistics'),
  TaskScheduler: () => t('overview.svc_tasks', 'task scheduler'),
  VisionCaptioner: () => t('overview.svc_vision', 'photo descriptions'),
};

/** "drive sdb at 57 °C, the processor at 81 °C": what is too hot (status_summary._hot_parts). */
export function hotWords(hot) {
  const h = hot || {};
  const parts = (Array.isArray(h.drives) ? h.drives : []).map((d) =>
    t('overview.hot_drive', 'drive {name} at {temp} °C', { name: d.name, temp: d.temp })
  );
  if (h.cpu != null) parts.push(t('overview.hot_cpu', 'the processor at {temp} °C', { temp: h.cpu }));
  return parts.join(', ');
}

/** "Bay 2 (WDC WD40EFRX)": where a drive taken out of use sits, in the reader's words. */
function outPlace(i) {
  const where = i.m2 ? t('rg.place_m2', 'M.2 slot {n}', { n: i.bay }) : t('rg.place_bay', 'Bay {n}', { n: i.bay });
  return i.model ? `${where} (${i.model})` : where;
}

export function itemText(i) {
  const subject = i.kind === 'service_stalled' && SERVICES[i.subject] ? SERVICES[i.subject]() : i.subject || '';
  const detail = i.hot
    ? hotWords(i.hot)
    : i.detail_key
      ? t(i.detail_key, i.detail || '', i.detail_params || {})
      : i.detail || '';
  // a kind this page has no sentence for shows the server's own sentence; the generic line only without one
  const msg = MESSAGES[i.kind]
    ? MESSAGES[i.kind](i)
    : detail
      ? '{detail}'
      : t('overview.unknown_item', 'Something needs attention: {subject}.');
  const text = msg
    .replace('{subject}', subject || i.kind || '')
    .replace('{detail}', detail)
    .replace('{files}', i.files || '')
    .replace('{until}', i.until || '');
  // someone who can't fix it is told who can (NUX-5)
  return i.tell_admin ? `${text} ${t('overview.tell_admin', 'Tell the person who manages Kiboto.')}` : text;
}

/** The status box as markup: one box for the alerts and the copy outside the NAS (status-box.js). */
export function statusHtml(summary, protection = null, user = currentUser()) {
  return statusBoxHtml(
    statusState({ summary, protection, user, rowText: itemText, canOpen: (place) => Boolean(ROUTES[place]) })
  );
}

/** REL-15: what the Recycle Bins hold, from the index (no disk is read). The copies outside the
 *  NAS are part of the status box now: they were a second box that could contradict the first. */
export function protectionHtml(p) {
  if (!p || !p.recycle_bytes) return '';
  // the household's rule (A11-UX-7), and a full bin lets its oldest items go sooner
  const days = Number(p.recycle_keep_days) || 30;
  return html`<p class="offsite-meta">${t('protect.recycle', 'Trash holds {size}; each item goes after {days} days, or sooner if it gets full.', { size: formatBytes(p.recycle_bytes), days })}</p>`;
}

/** The status in one sentence, for screen readers (UX-28). */
export function statusSentence(summary, protection = null, user = currentUser()) {
  return statusSaid(statusState({ summary, protection, user, rowText: itemText }));
}

const STATUS_EVERY_MS = 60000;
let _statusTimer = null;
const activeChecks = new WeakMap();

/** The box is read again once a minute while the Overview is on screen (it was read once per visit). */
function keepStatusCurrent(root) {
  if (_statusTimer || typeof setInterval !== 'function') return;
  _statusTimer = setInterval(() => {
    const hub = root.getElementById('management-hub-view');
    if (hub && hub.offsetParent !== null && !document.hidden) renderStatusSummary(root);
  }, STATUS_EVERY_MS);
}

// the tiles and Getting started load with the Overview, not with every page (first-load budget)
const hubTiles = () => import('./overview-tiles.js');

export async function renderStatusSummary(root = document) {
  const hub = root.getElementById('management-hub-view');
  if (!hub) return null;
  let box = root.getElementById('mgmt-status-summary');
  if (!box) {
    box = document.createElement('section');
    box.id = 'mgmt-status-summary';
    box.className = 'mgmt-status-summary';
    box.setAttribute('aria-label', t('overview.status_label', 'Status'));
    box.setAttribute('data-i18n-aria-label', 'overview.status_label');
    // the page's heading stays first (Overview 5), then the account card (setui-a)
    const head = hub.querySelector('#mgmt-home-account') || hub.querySelector('.mgmt-hub-heading');
    hub.insertBefore(box, head ? head.nextSibling : hub.firstChild);
    hubTiles()
      .then((m) => m.installHubTiles(root))
      .catch(() => {});
    box.addEventListener('click', (e) => {
      if (/** @type {HTMLElement} */ (e.target).closest('[data-ov-protect]')) {
        import('../protect-nas.js').then((m) => m.openProtectGuide()).catch(() => {});
        return;
      }
      if (/** @type {Element} */ (e.target).closest('[data-ov-retry]')) {
        renderStatusSummary(root);
        return;
      }
      const toggle = /** @type {HTMLElement | null} */ (/** @type {Element} */ (e.target).closest('[data-ov-toggle]'));
      if (toggle) {
        const open = toggle.getAttribute('aria-expanded') !== 'true';
        setListShown(open);
        toggle.setAttribute('aria-expanded', String(open));
        const list = box.querySelector('#ov-list');
        if (list) /** @type {HTMLElement} */ (list).hidden = !open;
        return;
      }
      const btn = /** @type {HTMLElement} */ (e.target).closest('[data-ov-open]');
      if (btn && ROUTES[btn.dataset.ovOpen]) ROUTES[btn.dataset.ovOpen]();
    });
  }
  // A retry or a second visit can finish before an earlier request. Keep the latest result,
  // including when the update check used by the tiles is slower than the status request.
  const check = Symbol();
  activeChecks.set(box, check);
  const current = () => activeChecks.get(box) === check && root.getElementById('mgmt-status-summary') === box;
  const isManagementVisible = () => {
    const overlay = root.getElementById ? root.getElementById('management-modal-overlay') : null;
    if (!overlay) return true;
    return (
      overlay.classList.contains('open') &&
      !overlay.classList.contains('window-minimized') &&
      overlay.style.display !== 'none'
    );
  };
  // Prime visible home blocks synchronously before first paint so hydrating cards
  // never push section.mgmt-home-block or #mgmt-status-summary down (CLS = 0).
  const signedInUser = currentUser();
  if (signedInUser) {
    const acc = root.getElementById('mgmt-home-account');
    if (acc && acc.hidden) acc.hidden = false;
    const me = root.getElementById('mgmt-home-me');
    if (me && me.hidden) me.hidden = false;
    const look = root.getElementById('mgmt-home-look');
    const tilesHost = root.getElementById('mgmt-home-tiles');
    const hasPrimedTiles = Boolean(tilesHost?.querySelector('.mgmt-home-tile'));
    const canSeeTiles =
      canOpen('storage', signedInUser) ||
      canOpen('backup', signedInUser) ||
      hasScope(signedInUser.scopes, 'system:view');
    if (look && look.hidden && !hasPrimedTiles && canSeeTiles) look.hidden = false;
  }
  let slowLoadingTimer = null;
  if (!box.dataset.read) {
    // Keep status summary hidden on initial fetch so healthy systems never flash and collapse a 68px banner.
    box.hidden = true;
    slowLoadingTimer = setTimeout(() => {
      if (current() && !box.dataset.read && currentUser() && isManagementVisible()) {
        box.innerHTML = statusBoxHtml(statusState({}));
        box.hidden = false;
      }
    }, 400);
  }
  box.setAttribute('aria-busy', 'true');
  const retry = box.querySelector('[data-ov-retry]');
  if (retry) retry.setAttribute('disabled', '');
  keepStatusCurrent(root);
  const [summaryRes, protectionRes] = await Promise.allSettled([
    api.get('/api/system/status-summary'),
    api.get('/api/system/protection'),
  ]);
  if (slowLoadingTimer) clearTimeout(slowLoadingTimer);
  if (!current()) return null;
  box.removeAttribute('aria-busy');
  if (summaryRes.status === 'rejected' || !Array.isArray(summaryRes.value?.items)) {
    // no box read as "nothing wrong": it now says that the status is not known, and why
    const state = statusState({
      error:
        (summaryRes.status === 'rejected' && summaryRes.reason) ||
        new Error(t('overview.unknown_desc', 'The status could not be read. That does not mean all is well.')),
    });
    box.innerHTML = statusBoxHtml(state);
    box.hidden = false;
    delete box.dataset.read;
    announceChange('status-summary', statusSaid(state));
    hubTiles()
      .then((m) => current() && m.renderHubExtras(root, null, null, null, current))
      .catch(() => {});
    return null;
  }
  const summary = summaryRes.value;
  // the mark on System (decision 5); its answer is the Overview's Updates tile too
  const watching = import('../update-mark.js').then((m) => m.refreshUpdateMark(root)).catch(() => null);
  const protection = protectionRes.status === 'fulfilled' && protectionRes.value?.level ? protectionRes.value : null;
  const unchecked = [...(summary.unchecked || [])];
  if (!protection) unchecked.push('offsite');
  // Only suppress warnings that this account can see in a dedicated tile.
  const user = currentUser();
  const drivesShown = canOpen('storage', user) && driveCounts(summary) !== null;
  // The tile gives a count, not a failing drive's name, urgency or replacement instructions.
  const other = {
    unchecked,
    items: summary.items.filter(
      (i) =>
        !drivesShown || i.level === 'critical' || i.kind === 'drive_out_of_use' || !String(i.kind).startsWith('drive_')
    ),
  };
  const copyWarning = !canOpen('backup', user) && protection?.level !== 'good' ? protection : null;
  box.dataset.read = '1';
  box.innerHTML = statusHtml(other, copyWarning, user);
  box.hidden = !other.items.length && !unchecked.length && !copyWarning;
  markStorage(summary, root);
  hubTiles()
    .then((m) => current() && m.renderHubExtras(root, protection, summary, watching, current))
    .catch(() => {});
  announceChange('status-summary', statusSentence({ ...summary, unchecked }, protection));
  return summary;
}
