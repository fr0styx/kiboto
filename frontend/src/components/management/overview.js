/**
 * Mission Control's Overview leads with what needs attention (UX-1), and an Advanced switch
 * keeps virtual machines, network, hardware, power and activity out of the everyday list (UX-2).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { formatBytes } from '../../format.js';
import { t } from '../../i18n.js';
import { escapeHtml } from '../../utils.js';
import { ROUTES } from '../../router.js';
import { ADVANCED_SECTIONS, advancedOn, saveAdvanced, isAdvancedSection } from '../../advanced.js';
import { KibotoEventBus } from '../../event-bus.js';
import { announceChange } from '../../a11y.js';
import { currentUser } from '../../route-access.js';
import { ADVANCED_OFF, leavePage, mark, tidyHeadings } from '../../hide-marks.js';
import { showToast } from '../../toast.js';
import { setListShown, statusBoxHtml, statusSaid, statusState } from './status-box.js';

export { ADVANCED_SECTIONS, advancedOn };

/** The switch in Mission Control: saved to the person's account (UX-23). */
export async function setAdvanced(on) {
  applyAdvanced(on);
  if (!on) leaveAdvancedPage();
  const saved = await saveAdvanced(on, api);
  // a failed save was silent, so the choice came back at the next sign-in
  if (saved === false)
    showToast(
      t('mgmt.advanced_not_saved', 'That choice could not be saved to your account. It holds in this browser for now.'),
      'error'
    );
  return saved;
}

/** Switching Advanced off while on one of its pages goes back to the Overview: the page stayed
 *  open with nothing highlighted in the sidebar. */
export function leaveAdvancedPage(root = document) {
  return leavePage(ADVANCED_OFF, root);
}

KibotoEventBus.on?.('advanced:changed', (d) => applyAdvanced(d?.on));

/** Shows or hides the advanced places in the sidebar and on the Overview. */
export function applyAdvanced(on = advancedOn(), root = document) {
  // the sidebar's Advanced group is always there (X1): the switch no longer hides a page from it
  root.querySelectorAll('.mgmt-app-card').forEach((el) => {
    // one reason among others: it wrote `hidden` itself and so showed what the person's rights hide
    const s = el.dataset.mgmtTarget;
    if (ADVANCED_SECTIONS.includes(s)) mark(el, ADVANCED_OFF, !on && isAdvancedSection(s));
  });
  tidyHeadings(root);
  const sw = root.getElementById ? root.getElementById('mgmt-advanced-switch') : null;
  if (sw) sw.checked = on;
}

/**
 * "Show advanced tools" sits at the foot of the sidebar and is clear like it; only while sidebar entries
 * are under it (the sidebar scrolls and is not at its end) does it take the window's tint (.foot-over).
 * @param {HTMLElement} side the scrolling sidebar
 * @param {Element} nav its entries, whose height changes when a group folds
 */
export function watchSidebarFoot(side, nav) {
  const update = () => side.classList.toggle('foot-over', side.scrollHeight - side.scrollTop - side.clientHeight > 2);
  side.addEventListener('scroll', update, { passive: true });
  if (typeof ResizeObserver === 'function') new ResizeObserver(update).observe(nav);
  update();
}

export function installAdvancedSwitch(root = document) {
  const nav = root.querySelector('.mgmt-sidebar-nav');
  if (!nav || root.getElementById('mgmt-advanced-switch')) return applyAdvanced();
  const row = document.createElement('label');
  row.className = 'mgmt-advanced-row';
  // the texts carry their keys, so a change of language reaches them; the icon is what a narrow
  // sidebar shows, where the switch was a bare checkbox with no name (SET-12)
  row.title = t('mgmt.advanced_desc', 'On the desktop, dock and phone, and expert details in windows');
  row.setAttribute('data-i18n-title', 'mgmt.advanced_desc');
  row.innerHTML = `<input type="checkbox" id="mgmt-advanced-switch" role="switch">
    <svg class="mgmt-sidebar-svg mgmt-advanced-icon" aria-hidden="true"><use href="#i-sliders"/></svg>
    <span><strong data-i18n="mgmt.advanced">${escapeHtml(t('mgmt.advanced', 'Show advanced tools'))}</strong>
    <small data-i18n="mgmt.advanced_desc">${escapeHtml(t('mgmt.advanced_desc', 'On the desktop, dock and phone, and expert details in windows'))}</small></span>`;
  nav.appendChild(row);
  const side = nav.closest('.mgmt-sidebar');
  if (side instanceof HTMLElement) watchSidebarFoot(side, nav);
  row
    .querySelector('input')
    .addEventListener('change', (e) => setAdvanced(/** @type {HTMLInputElement} */ (e.target).checked));
  applyAdvanced();
}

const MESSAGES = {
  drive_failing: () =>
    t('overview.drive_failing', 'Drive {subject} is failing. Copy what is on it elsewhere and replace it.'),
  drive_warning: () => t('overview.drive_warning', 'Drive {subject} shows early warning signs.'),
  drive_attention: () => t('overview.drive_attention', 'Drive {subject} needs attention: {detail}.'),
  storage_full: () => t('overview.storage_full', 'Storage is {subject} full.'),
  pool_degraded: () =>
    t('overview.pool_degraded', 'Storage pool {subject} is degraded: your data has less protection.'),
  pool_missing: () => t('overview.pool_missing', "Storage pool {subject} was not found: its files can't be reached."),
  disk_disabled: () => t('overview.disk_disabled', 'Disk {subject} is out of the pool. Replace or reconnect it.'),
  disk_errors: () => t('overview.disk_errors', 'Disk {subject} reports read or write errors.'),
  pool_full: () => t('overview.pool_full', 'Storage pool {subject} is {detail} full.'),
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
      'The UPS stopped answering during a power cut. Shut the NAS down by hand if the power stays off.'
    ),
  ups_unreadable: () => t('overview.ups_unreadable', 'A UPS was found, but Kiboto cannot read it.'),
  power_nobody: () => t('overview.power_nobody', 'Nothing can switch the NAS off when the UPS battery runs out.'),
  too_hot: (i) =>
    i && i.hot
      ? t(
          'overview.too_hot_what',
          'Too hot: {detail}. The fans run at full speed; check that nothing blocks the air around the NAS.'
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

export function itemText(i) {
  const subject = i.kind === 'service_stalled' && SERVICES[i.subject] ? SERVICES[i.subject]() : i.subject || '';
  const msg = MESSAGES[i.kind]
    ? MESSAGES[i.kind](i)
    : t('overview.unknown_item', 'Something needs attention: {subject}.');
  const detail = i.hot
    ? hotWords(i.hot)
    : i.detail_key
      ? t(i.detail_key, i.detail || '', i.detail_params || {})
      : i.detail || '';
  const text = msg
    .replace('{subject}', subject || i.kind || '')
    .replace('{detail}', detail)
    .replace('{files}', i.files || '');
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
  return html`<p class="offsite-meta">${t('protect.recycle', 'The Recycle Bins hold {size}; each item goes after 30 days.', { size: formatBytes(p.recycle_bytes) })}</p>`;
}

/** The status in one sentence, for screen readers (UX-28). */
export function statusSentence(summary, protection = null, user = currentUser()) {
  return statusSaid(statusState({ summary, protection, user, rowText: itemText }));
}

const STATUS_EVERY_MS = 60000;
let _statusTimer = null;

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
  // "checking" stands where the answer will: the page no longer jumps when it arrives
  if (!box.dataset.read) box.innerHTML = statusBoxHtml(statusState({}));
  box.hidden = false;
  keepStatusCurrent(root);
  const [summaryRes, protectionRes] = await Promise.allSettled([
    api.get('/api/system/status-summary'),
    api.get('/api/system/protection'),
  ]);
  if (summaryRes.status === 'rejected') {
    // no box read as "nothing wrong": it now says that the status is not known, and why
    const state = statusState({ error: summaryRes.reason });
    box.innerHTML = statusBoxHtml(state);
    delete box.dataset.read;
    announceChange('status-summary', statusSaid(state));
    hubTiles()
      .then((m) => m.renderHubExtras(root, null, null))
      .catch(() => {});
    return null;
  }
  const summary = summaryRes.value;
  // the mark on System (decision 5); its answer is the Overview's Updates tile too
  const watching = import('../update-mark.js').then((m) => m.refreshUpdateMark(root)).catch(() => null);
  const protection = protectionRes.status === 'fulfilled' ? protectionRes.value : null;
  box.dataset.read = '1';
  box.innerHTML = statusHtml(summary, protection) + protectionHtml(protection);
  hubTiles()
    .then((m) => m.renderHubExtras(root, protection, summary, watching))
    .catch(() => {});
  announceChange('status-summary', statusSentence(summary, protection)); // UX-28: only when it changes
  return summary;
}

const GROUP_PREF = 'kiboto_sidebar_advanced_open';

/** Opens or folds the sidebar's Advanced group (X1); this browser remembers it. */
export function setAdvancedGroup(open, root = document) {
  const toggle = root.getElementById ? root.getElementById('mgmt-advanced-group') : null;
  const nav = root.querySelector('.mgmt-sidebar-nav');
  if (!toggle || !nav) return;
  toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
  nav.classList.toggle('advanced-folded', !open);
  try {
    localStorage.setItem(GROUP_PREF, open ? '1' : '0');
  } catch {
    /* private window: it opens again next time */
  }
}

/** Folded until someone opens it: the sidebar then fits the default window (SET-17 measured 941 px open). */
function groupOpen() {
  try {
    return localStorage.getItem(GROUP_PREF) === '1';
  } catch {
    return false;
  }
}

export function installSidebarGroups(root = document) {
  const toggle = root.getElementById ? root.getElementById('mgmt-advanced-group') : null;
  if (!toggle || toggle.dataset.bound) return;
  toggle.dataset.bound = '1';
  toggle.addEventListener('click', () => setAdvancedGroup(toggle.getAttribute('aria-expanded') !== 'true', root));
  setAdvancedGroup(groupOpen(), root);
}
