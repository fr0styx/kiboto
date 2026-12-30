/**
 * Built-in standalone Security Hub app.
 * Consolidates Security posture, guided remediation, baseline profiles & snooze,
 * posture score history & scheduled checks, OS security updates, Ransomware Guard,
 * ClamAV Malware & Quarantine, Firewall / IP policy & allowlist / IP blocks /
 * Listening ports / Active sessions / Failed sign-ins, Hardware Security,
 * Container Vulnerability Scan, and share-safe audit report export.
 * Lazy-loaded on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { invalidateSwrPrefix, isSwrSame, readSwr, writeSwr } from '../../app-swr.js';
import { setStateHooks, applyPendingAppState } from '../dock/app-state-registry.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatDateTime, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import '../../styles/security-lazy.css';
import { attachFilterChipBar, attachMobileCardTables, attachMobileOverflowBar } from '../../ui/mobile-primitives.js';
import { openMobileSheet } from '../../mobile-sheet.js';
import { addLateIcons } from '../../icons/late-icons.js';

addLateIcons();

await loadTexts('security');

export const WIN_ID = 'security-hub-window';
export const DOCK_ID = 'security-hub';
export const ICON = '#i-security-hub';

const TABS = /** @type {const} */ (['overview', 'ransomware', 'malware', 'network', 'hardware']);
const VALID_PORT_FILTERS = new Set(['all', 'exposed']);
const VALID_BLOCK_FILTERS = new Set(['all', 'temp', 'perm']);
const LIVE_POLL_MS = 4000;
const LIVE_POLL_MAX = 60;

const PATHS = {
  shieldOk: 'M12 3l7 3v5c0 4.5-3 8.2-7 10-4-1.8-7-5.5-7-10V6l7-3z M9 12l2 2 4-4',
  shieldAlert: 'M12 3l7 3v5c0 4.5-3 8.2-7 10-4-1.8-7-5.5-7-10V6l7-3z M12 8v4 M12 15.5h.01',
  lock: 'M6 11h12v9H6z M8 11V8a4 4 0 0 1 8 0v3',
  scan: 'M11 4a7 7 0 1 0 4.9 11.9L20 20 M11 8v6 M8 11h6',
  net: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M3.5 9h17 M3.5 15h17 M12 3a13 13 0 0 1 0 18 M12 3a13 13 0 0 0 0 18',
  chip: 'M7 7h10v10H7z M10 3v4 M14 3v4 M10 17v4 M14 17v4 M3 10h4 M3 14h4 M17 10h4 M17 14h4',
  refresh: 'M20 12a8 8 0 1 1-2.3-5.6L20 8.5 M20 4v4.5h-4.5',
  settings: 'M4 7h16 M4 12h16 M4 17h16 M9 5v4 M15 10v4 M11 15v4',
  check: 'M5 12l5 5 9-10',
  alert: 'M12 4L3 19h18L12 4z M12 10v4 M12 16.5h.01',
  download: 'M12 3v12 M7 10l5 5 5-5 M4 19h16',
};

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('sechub.title', 'Security');

/** @type {any} */
let _data = null;
/** @type {'overview' | 'ransomware' | 'malware' | 'network' | 'hardware'} */
let _activeTab = 'overview';
let _loading = false;
let _busy = false;
let _errorMsg = '';
let _loadSeq = 0;
/** Suggested fixes (later-security): components/security-app/app-fixes.js once imported, and how many
 *  summaries were read (the card reads its list again after each). @type {any} */
let _fixesMod = null;
let _summaryStamp = 0;
let _portFilter = 'all';
let _blockFilter = 'all';
let _blockSearch = '';
let _blockIp = '';
let _blockReason = '';
let _blockHours = '24';
let _allowCidr = '';
let _allowNote = '';
let _snoozeOpenId = '';
let _snoozeDays = '7';
let _snoozeReason = '';
let _auditFoldOpen = false;
/** @type {(() => void) | null} */
let _stopSideScroll = null;
/** @type {(() => void) | null} */
let _stopTableCards = null;
/** @type {ReturnType<typeof attachMobileOverflowBar> | null} */
let _overflowBar = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let _livePollTimer = null;
let _livePollTicks = 0;
/** @type {(() => void) | null} */
let _unsubJobs = null;
/** @type {(() => void) | null} */
let _unsubRefresh = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let _blockSearchTimer = null;
/** @type {(() => void) | null} */
let _onVisibilityChange = null;
/** @type {MutationObserver | null} */
let _winStateObserver = null;
let _deferredRefresh = false;

function isOpen() {
  const win = document.getElementById(WIN_ID);
  return Boolean(win && win.classList.contains('open'));
}

function isSecurityActive() {
  const win = document.getElementById(WIN_ID);
  if (
    !win ||
    !win.classList.contains('open') ||
    win.classList.contains('window-minimized') ||
    win.hidden ||
    win.hasAttribute('inert') ||
    win.style.display === 'none'
  ) {
    return false;
  }
  return !(typeof document !== 'undefined' && document.hidden);
}

function svgIcon(name, cls = 'sechub-svg') {
  const d = PATHS[name] || PATHS.shieldOk;
  return html`<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${d}" /></svg>`;
}

function statusPill(cls, label) {
  return html`<span class="sechub-pill ${cls}"><span class="sechub-dot" aria-hidden="true"></span>${label}</span>`;
}

function tabLabel(tab) {
  switch (tab) {
    case 'overview':
      return t('sechub.tab_overview', 'Overview');
    case 'ransomware':
      return t('sechub.tab_ransomware', 'Ransomware Guard');
    case 'malware':
      return t('sechub.tab_malware', 'Malware & Quarantine');
    case 'network':
      return t('sechub.tab_network', 'Network & Access');
    case 'hardware':
      return t('sechub.tab_hardware', 'Apps & Hardware');
    default:
      return tab;
  }
}

function fmtWhen(ts) {
  if (!ts) return t('sechub.never', 'Never');
  return formatDateTime(Number(ts) * 1000);
}

function statusPillClass(level) {
  const s = String(level || '').toLowerCase();
  if (s === 'ok' || s === 'pass' || s === 'secure' || s === 'enabled' || s === 'on') return 'is-ok';
  if (s === 'warn' || s === 'warning' || s === 'waiting' || s === 'medium' || s === 'high') return 'is-warn';
  if (s === 'attention' || s === 'critical' || s === 'fail' || s === 'blocked' || s === 'failure') return 'is-crit';
  return 'is-muted';
}

function postureLabel(status) {
  if (status === 'attention') return t('sechub.posture_attention', 'Action needed');
  if (status === 'warn') return t('sechub.posture_warn', 'Needs review');
  return t('sechub.posture_ok', 'Protected');
}

function advisorCheckBadge(check) {
  if (check?.suppressed) {
    const isPerm = check.suppression?.until == null;
    return {
      cls: 'is-muted',
      label: isPerm ? t('sechub.accepted_badge', 'Risk accepted') : t('sechub.snoozed_badge', 'Snoozed'),
    };
  }
  if (typeof check?.passed === 'boolean') {
    if (check.passed) {
      return { cls: 'is-ok', label: t('sechub.check_pass', 'Passed') };
    }
    const sev = String(check.severity || 'warn').toLowerCase();
    if (sev === 'critical') return { cls: 'is-crit', label: t('sechub.sev_critical', 'Critical') };
    if (sev === 'high') return { cls: 'is-warn', label: t('sechub.sev_high', 'High') };
    if (sev === 'medium') return { cls: 'is-warn', label: t('sechub.sev_medium', 'Medium') };
    return { cls: 'is-warn', label: t('sechub.check_warn', 'Warning') };
  }
  const st = String(check?.status || 'ok');
  return { cls: statusPillClass(st), label: st };
}

function firewallWhyNot(code) {
  if (code === 'host') {
    return t('sechub.fw_why_host', 'Firewall is managed by the host operating system in Companion mode.');
  }
  if (code === 'no_nft') {
    return t('sechub.fw_why_no_nft', 'nftables is not installed on this host.');
  }
  if (code === 'no_cap') {
    return t('sechub.fw_why_no_cap', 'Kiboto lacks CAP_NET_ADMIN permission to load firewall rules.');
  }
  return code || t('sechub.fw_unavailable', 'Firewall control is not available on this host.');
}

function formatGuardSource(src) {
  if (!src) return '';
  if (typeof src === 'string') return src;
  if (typeof src === 'object') {
    return [src.user, src.ip, src.example].filter(Boolean).join(' · ');
  }
  return String(src);
}

function formatGuardSnapshot(entry) {
  if (!entry) return '';
  if (typeof entry === 'string') return entry;
  if (typeof entry === 'object') {
    const target = entry.name || [entry.pool, entry.share].filter(Boolean).join('/');
    const detail = entry.ok === false ? entry.error || t('sechub.action_failed', 'Action failed.') : '';
    return [target, detail].filter(Boolean).join(' — ');
  }
  return String(entry);
}

function actionUrlLabel(url) {
  switch (url) {
    case '#action:open-users-mfa':
      return t('sechub.open_mfa', 'Two-step sign-in settings');
    case '#action:open-people':
      return t('sechub.open_people', 'People settings');
    case '#action:open-storage-shares':
      return t('sechub.open_shares', 'Shared folders');
    case '#action:open-api-tokens':
      return t('sechub.open_tokens', 'API tokens');
    case '#action:open-setup-wizard':
      return t('sechub.open_wizard', 'Password settings');
    case '#action:open-apps-updates':
      return t('sechub.open_apps', 'Apps & Updates');
    case '#action:open-updates':
      return t('sechub.open_updates', 'Open Updates');
    case '#action:open-restart':
      return t('sechub.open_restart', 'Open Restart');
    case '#action:restart-now':
      return t('sechub.restart_now', 'Restart now');
    case '#action:restart-tonight':
      return t('sechub.restart_tonight', 'Tonight at 03:00');
    case '#action:open-https-guide':
      return t('sechub.open_https_guide', 'HTTPS setup guide');
    case '#tab:ransomware':
      return t('sechub.action_open_rg', 'Open Ransomware Guard');
    default:
      return t('sechub.open_guide', 'Open guide');
  }
}

/** The restart itself for who may do it, where it works from here (asked first, as on System > Restart);
 * else only the page, which says why not. */
let _restartHere = false;
/** @type {{ phase?: string, tonight?: boolean }} how it stands with a restart at 03:00 (night-restart.js) */
let _night = {};
const nightPlanned = () => ['planned', 'waiting'].includes(_night.phase || '');
const nightUrl = () => {
  if (nightPlanned()) return '#action:open-updates'; // it is called off there
  return ['offer', 'called_off'].includes(_night.phase || '') && _night.tonight ? '#action:restart-tonight' : '';
};
const nightText = () =>
  _night.phase === 'waiting'
    ? t('nrs.t_waiting', 'Waiting to restart')
    : t('sechub.restart_planned', 'Restarts at 03:00. You can call it off in Settings, Updates.');
const restartUrl = () => (_restartHere ? '#action:restart-now' : '#action:open-restart');

async function restartTonight() {
  try {
    _night = await api.post('/api/system/night-restart', { tonight: true });
    showToast(nightText(), 'success');
    document.dispatchEvent(new CustomEvent('kiboto:night-restart', { detail: WIN_ID })); // Updates may be open behind this
  } catch (e) {
    showToast(e instanceof Error ? e.message : String(e), 'error');
    return;
  }
  _summaryStamp += 1;
  renderAll();
  // the button that was pressed is gone: its entry's first one has the focus
  const mine = Array.from(document.querySelectorAll('.sechub-need-acts')).find((acts) =>
    acts.querySelector(`[data-sh-action-url="${restartUrl()}"]`)
  );
  mine?.querySelector('button')?.focus();
}

// planned or called off in the bell or in Updates while Security is open
document.addEventListener('kiboto:night-restart', (e) => {
  if (/** @type {CustomEvent} */ (e).detail !== WIN_ID && isOpen()) void lookAtRestart();
});

async function lookAtRestart() {
  if (!_data?.overview?.updates?.restart_needed) return;
  const m = await import('../management/power-switch.js');
  const can = Boolean(await m.restartHere().catch(() => null));
  const night = can ? await api.get('/api/system/night-restart').catch(() => null) : null; // Kiboto OS only
  if ((can === _restartHere && night?.phase === _night.phase) || !isOpen()) return;
  _restartHere = can;
  _night = night || {};
  _summaryStamp += 1;
  renderAll();
}

function openMgmtPane(section, pane = undefined) {
  const w = /** @type {any} */ (window);
  if (typeof w.openManagementSection === 'function') {
    w.openManagementSection(section, pane);
  } else if (typeof w.openManagementWindow === 'function') {
    w.openManagementWindow(section, pane);
  }
}

function openActionUrl(url) {
  if (!url) return;
  if (url.startsWith('#tab:')) {
    const target = url.slice(5);
    if (TABS.includes(/** @type {any} */ (target))) selectTab(/** @type {any} */ (target));
    return;
  }
  switch (url) {
    case '#action:open-users-mfa':
      openMgmtPane('mgmt-sec-system-group', 'mgmt-pane-account');
      return;
    case '#action:open-people':
      openMgmtPane('mgmt-sec-system-group', 'mgmt-pane-users');
      return;
    case '#action:open-storage-shares':
      openMgmtPane('mgmt-sec-shares', 'mgmt-pane-storage-shares');
      return;
    case '#action:open-api-tokens':
      openMgmtPane('mgmt-sec-system-group', 'mgmt-pane-connections');
      return;
    case '#action:open-setup-wizard': {
      const w = /** @type {any} */ (window);
      if (typeof w.openSetupWizard === 'function') w.openSetupWizard();
      else openMgmtPane('mgmt-sec-system-group', 'mgmt-pane-security');
      return;
    }
    case '#action:open-apps-updates': {
      const w = /** @type {any} */ (window);
      if (typeof w.openContainersManager === 'function') w.openContainersManager({ view: 'updates' });
      else openMgmtPane('mgmt-sec-system-group', 'mgmt-pane-apps');
      return;
    }
    case '#action:open-updates':
      openMgmtPane('settings/system/updates'); // a page of its own (it was a part of About)
      return;
    case '#action:open-restart':
      openMgmtPane('settings/system/restart');
      return;
    case '#action:restart-now':
      void import('../management/power-switch.js').then((m) => m.askRestart());
      return;
    case '#action:restart-tonight':
      void restartTonight();
      return;
    case '#action:open-https-guide': {
      const w = /** @type {any} */ (window);
      if (typeof w.openHttpsGuideModal === 'function') {
        w.openHttpsGuideModal();
      } else {
        void import('../../management-dom.js')
          .then((d) => d.ensureManagementDom?.())
          .then(() => import('../management/security.js'))
          .then((m) => m.openHttpsGuideModal?.())
          .catch(() => openMgmtPane('mgmt-sec-system-group', 'mgmt-pane-security'));
      }
      return;
    }
    default:
      openMgmtPane('mgmt-sec-system-group', 'mgmt-pane-security');
  }
}

function renderActionUrlControl(url) {
  if (!url) return '';
  if (url.startsWith('https://')) {
    return html`<a class="sechub-link" href="${url}" target="_blank" rel="noopener noreferrer">
      <span>${actionUrlLabel(url)}</span>
      <span aria-hidden="true">↗</span>
    </a>`;
  }
  return html`<button type="button" class="sechub-link" data-sh-action-url="${url}">
    <span>${actionUrlLabel(url)}</span>
    <span aria-hidden="true">›</span>
  </button>`;
}

function hideWindow(win, how) {
  /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.(WIN_ID);
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

export function closeSecurityApp() {
  /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.(WIN_ID);
  const win = document.getElementById(WIN_ID);
  _loadSeq += 1;
  _data = null;
  _activeTab = 'overview';
  _loading = false;
  _busy = false;
  _errorMsg = '';
  _portFilter = 'all';
  _blockFilter = 'all';
  _blockSearch = '';
  _blockIp = '';
  _blockReason = '';
  _blockHours = '24';
  _allowCidr = '';
  _allowNote = '';
  _snoozeOpenId = '';
  _snoozeDays = '7';
  _snoozeReason = '';
  _auditFoldOpen = false;
  _stopSideScroll?.();
  _stopSideScroll = null;
  _stopTableCards?.();
  _stopTableCards = null;
  _overflowBar?.destroy();
  _overflowBar = null;
  stopLivePoll();
  if (_blockSearchTimer !== null) {
    clearTimeout(_blockSearchTimer);
    _blockSearchTimer = null;
  }
  _deferredRefresh = false;
  if (_onVisibilityChange && typeof document !== 'undefined') {
    document.removeEventListener('visibilitychange', _onVisibilityChange);
    _onVisibilityChange = null;
  }
  if (_winStateObserver) {
    _winStateObserver.disconnect();
    _winStateObserver = null;
  }
  _unsubJobs?.();
  _unsubJobs = null;
  _unsubRefresh?.();
  _unsubRefresh = null;
  _summaryStamp = 0;
  _fixesMod?.reset?.();
  if (!win) return;
  hideWindow(win, 'close');
  win.remove();
}

/** A check's name in the reader's words: the same text Settings → Security shows (the server's English when there is none). */
function checkTitle(c) {
  const fallback = c.name || c.title || c.id || '';
  return c.id ? t(`sec.check.${c.id}`, fallback) : fallback;
}

/** Why a check needs a look, in the reader's words when the server said what goes into the sentence (`params`). */
function checkWhy(c) {
  const fallback = c.details || c.message || c.detail || '';
  if (!c.id || !fallback || !c.params || typeof c.params !== 'object') return fallback;
  return t(`sec.check.${c.id}.${c.variant || 'look'}`, fallback, c.params);
}

function advisorIssueDescription(c) {
  if (!c || !c.id) return '';
  const issues = Array.isArray(_data?.overview?.advisor?.issues) ? _data.overview.advisor.issues : [];
  const slug = `sec-issue-${String(c.id).replace(/_/g, '-')}`;
  const hit = issues.find((i) => i && (i.check_id === c.id || i.id === slug));
  return hit && typeof hit.description === 'string' ? hit.description : '';
}

function effectiveActionUrl(c) {
  if (c?.id === 'https_transport') return '#action:open-https-guide';
  return c?.action_url || '';
}

function isActionableCheck(c) {
  if (!c || c.passed !== false || c.suppressed) return false;
  if (String(c.severity || '').toLowerCase() === 'info') return false;
  if (c.penalty !== undefined && c.penalty !== null && Number(c.penalty) <= 0) return false;
  return true;
}

function tabCounts() {
  const d = _data;
  if (!d) return { overview: 0, ransomware: 0, malware: 0, network: 0, hardware: 0 };
  const att = Number(d.posture?.attention_count || 0);
  const overviewCount = Math.max(att, buildNeedsList().length);
  const rgAlert = d.ransomware?.guard?.frozen ? 1 : 0;
  const qCount = (d.malware?.scanner?.quarantine || []).length;
  const blocks = (d.network?.ip_blocks || []).length;
  const seriousApps = (d.hardware?.app_scan?.apps || []).filter((a) => a.serious).length;
  const sbWait = d.hardware?.secure_boot_status === 'waiting' ? 1 : 0;
  return {
    overview: overviewCount,
    ransomware: rgAlert,
    malware: qCount,
    network: blocks,
    hardware: seriousApps + sbWait,
  };
}

function syncTabStrip(win) {
  const counts = tabCounts();
  const winTitle = win.querySelector('#sechub-win-title');
  if (winTitle) winTitle.textContent = appTitle();
  const tablist = win.querySelector('#sechub-tablist');
  if (tablist) tablist.setAttribute('aria-label', t('sechub.tabs_aria', 'Security sections'));
  for (const tab of TABS) {
    const btn = /** @type {HTMLButtonElement | null} */ (win.querySelector(`#sechub-tab-${tab}`));
    if (!btn) continue;
    const active = tab === _activeTab;
    btn.setAttribute('aria-selected', active ? 'true' : 'false');
    btn.setAttribute('tabindex', active ? '0' : '-1');
    btn.classList.toggle('is-active', active);
    const lbl = btn.querySelector('.sechub-tab-label');
    if (lbl) lbl.textContent = tabLabel(tab);
    const badge = /** @type {HTMLElement | null} */ (btn.querySelector('.sechub-tab-badge'));
    const n = counts[tab] || 0;
    if (badge) {
      badge.textContent = n > 0 ? formatNumber(n) : '';
      badge.hidden = n === 0;
      badge.classList.toggle('hidden', n === 0);
      badge.classList.toggle('is-crit', (tab === 'ransomware' || tab === 'malware') && n > 0);
      badge.classList.toggle('is-warn', tab !== 'ransomware' && tab !== 'malware' && n > 0);
    }
  }
}

function buildStatusSummary() {
  const d = _data;
  if (!d) return _loading ? t('sechub.loading', 'Loading security status…') : '';
  const evalAt = d.posture?.evaluated_at || d.overview?.advisor?.evaluated_at;
  const checkedPart = evalAt ? t('sechub.status_checked', 'Last checked {when}', { when: fmtWhen(evalAt) }) : '';
  const fwOn = Boolean(d.network?.firewall?.enabled);
  const rgOn = Boolean(d.ransomware?.guard?.enabled);
  const protPart =
    fwOn && rgOn
      ? t('sechub.status_protections_both', 'Firewall and ransomware protection are on')
      : rgOn
        ? t('sechub.status_protections_rg', 'Ransomware protection is on')
        : fwOn
          ? t('sechub.status_protections_fw', 'Host firewall is on')
          : t('sechub.status_protections_idle', 'Review protection settings below');
  return [checkedPart, protPart].filter(Boolean).join(' · ');
}

/**
 * Builds plain-English prioritized action items ("Needs a look") from real summary data.
 */
function buildNeedsList() {
  const d = _data;
  if (!d) return [];
  const items = [];
  const rg = d.ransomware?.guard || {};
  const quarantine = Array.isArray(d.malware?.scanner?.quarantine) ? d.malware.scanner.quarantine : [];
  const updates = d.overview?.updates || {};
  const checks = Array.isArray(d.overview?.advisor?.checks) ? d.overview.advisor.checks : [];
  const sbStatus = d.hardware?.secure_boot_status || 'off';
  const apps = Array.isArray(d.hardware?.app_scan?.apps) ? d.hardware.app_scan.apps : [];
  const serious = apps.filter((a) => a.serious);

  if (rg.frozen) {
    const srcText = [rg.reason, formatGuardSource(rg.source)].filter(Boolean).join(' · ');
    items.push({
      severity: 'crit',
      tag: t('sechub.rg_state_frozen', 'Frozen'),
      icon: 'lock',
      title: t('sechub.rg_frozen_title', 'Shares are frozen due to suspected ransomware'),
      why: srcText || t('sechub.why_rg_frozen', 'Writable shares were paused automatically to keep your files safe.'),
      todo: t('sechub.todo_rg_frozen', 'Disconnect the affected device, review recent events, then unfreeze writes.'),
      jump: 'ransomware',
      actionLabel: t('sechub.action_open_rg', 'Open Ransomware Guard'),
    });
  }

  if (quarantine.length > 0) {
    const first = quarantine[0];
    items.push({
      severity: 'crit',
      tag: t('sechub.mw_quarantine_title', 'Quarantine'),
      icon: 'scan',
      title: t('sechub.mw_q_count', '{count, plural, one {# quarantined file} other {# quarantined files}}', {
        count: quarantine.length,
      }),
      why:
        first?.name && first?.threat
          ? `${first.name} (${first.threat})`
          : t(
              'sechub.why_quarantine',
              '{count, plural, one {# incoming file was flagged and isolated in quarantine.} other {# incoming files were flagged and isolated in quarantine.}}',
              { count: quarantine.length }
            ),
      todo: t(
        'sechub.todo_quarantine',
        'Review quarantined files and delete threats permanently or restore safe files.'
      ),
      jump: 'malware',
      actionLabel: t('sechub.action_open_mw', 'Review quarantine'),
    });
  }

  if (updates.failed) {
    items.push({
      severity: 'crit',
      tag: t('sechub.updates_failed', 'Install failed'),
      icon: 'alert',
      title: t('sechub.updates_title', 'OS Security Updates'),
      why: t('sechub.why_updates_failed', 'The last automatic OS security update did not complete.'),
      todo: t('sechub.todo_updates_failed', 'Open Security settings to check update logs and retry.'),
      actionUrl: '#action:open-updates',
      jump: '',
      actionLabel: t('sechub.open_updates', 'Open Updates'),
    });
  }

  const failedChecks = checks.filter(isActionableCheck).sort((a, b) => {
    const rank = (s) => (s === 'critical' ? 0 : s === 'high' ? 1 : s === 'medium' ? 2 : 3);
    return rank(String(a.severity || '').toLowerCase()) - rank(String(b.severity || '').toLowerCase());
  });

  for (const c of failedChecks) {
    const badge = advisorCheckBadge(c);
    const aUrl = effectiveActionUrl(c);
    const issueDesc = advisorIssueDescription(c);
    const whyText =
      checkWhy(c) || issueDesc || t('sechub.why_advisor', 'A recommended safeguard is missing or needs review.');
    const isRgOff = c.id === 'ransomware_guard_off';
    items.push({
      severity: badge.cls === 'is-crit' ? 'crit' : 'warn',
      tag: badge.label,
      icon: 'shieldAlert',
      title: checkTitle(c),
      why: whyText,
      desc: issueDesc && issueDesc !== whyText ? issueDesc : '',
      todo: c.remediation || t('sechub.todo_advisor', 'Open Security settings to apply the recommended fix.'),
      fix: c.fix || '',
      fixLabel: c.fix_label || t('sechub.fix_now', 'Fix now'),
      inlineAct: isRgOff ? 'rg-enable' : '',
      inlineLabel: isRgOff ? t('sechub.rg_turn_on', 'Turn on guard') : '',
      actionUrl: aUrl,
      jump: '',
      actionLabel: aUrl ? actionUrlLabel(aUrl) : t('sechub.open_in_settings', 'Open in Settings'),
    });
  }

  if (updates.restart_needed) {
    const pkgs = (updates.restart_packages || []).join(', ');
    items.push({
      severity: 'warn',
      tag: t('sechub.updates_restart', 'Restart needed'),
      icon: 'alert',
      title: t('sechub.updates_restart_title', 'Restart to finish security updates'),
      why: pkgs || t('sechub.updates_title', 'OS Security Updates'),
      todo: nightPlanned()
        ? nightText()
        : t('sechub.todo_updates_restart', 'Restart this machine at a convenient time, so it uses the new versions.'),
      actionUrl: restartUrl(),
      firstUrl: nightUrl(),
      jump: '',
      actionLabel: actionUrlLabel(restartUrl()),
    });
  }

  if (sbStatus === 'waiting') {
    items.push({
      severity: 'warn',
      tag: t('sechub.hw_secure_boot', 'Secure Boot'),
      icon: 'chip',
      title: t('sechub.sb_waiting_title', 'Secure Boot key enrollment pending'),
      why: t(
        'sechub.sb_waiting_desc',
        'Restart the machine and enroll the queued MOK key on the console screen so signed storage modules load.'
      ),
      todo: t('sechub.todo_sb_waiting', 'Restart and enroll the pending Secure Boot key on the console screen.'),
      jump: 'hardware',
      actionLabel: t('sechub.action_open_hw', 'Review Apps & Hardware'),
    });
  }

  const hasAdvisorAppIssue =
    failedChecks.some((c) => c.id === 'app_scan' || c.id === 'app_weaknesses') ||
    (d.overview?.advisor?.issues || []).some(
      (i) => i?.id === 'sec-issue-app-scan' || i?.id === 'sec-issue-app-weaknesses'
    );
  if (serious.length > 0 && !hasAdvisorAppIssue) {
    const hasKev = serious.some((a) => a.kev);
    items.push({
      severity: hasKev ? 'crit' : 'warn',
      tag: hasKev ? t('sechub.ascan_kev', 'Known exploited') : t('sechub.ascan_fixable', 'Fix available'),
      icon: 'chip',
      title: t(
        'sechub.ascan_serious_count',
        '{count, plural, one {# app has fixable serious findings} other {# apps have fixable serious findings}}',
        { count: serious.length }
      ),
      why: serious
        .map((a) => a.name)
        .filter(Boolean)
        .join(', '),
      todo: t('sechub.todo_ascan', 'Open Apps & Hardware to see affected apps and update their container images.'),
      jump: 'hardware',
      actionLabel: t('sechub.action_open_hw', 'Review Apps & Hardware'),
    });
  }

  if (d.network?.firewall?.trial) {
    items.push({
      severity: 'warn',
      tag: t('sechub.fw_title', 'Host Firewall'),
      icon: 'net',
      title: t('sechub.fw_trial_title', 'Firewall trial active'),
      why: t('sechub.fw_trial_desc', 'Confirm you can still reach Kiboto, or it will automatically revert.'),
      todo: t('sechub.fw_keep_tip', 'Confirm and keep the firewall enabled'),
      jump: 'network',
      actionLabel: t('sechub.action_open_net', 'Review Network & Access'),
    });
  }

  return items;
}

function renderTopBar(win) {
  const top = win.querySelector('#sechub-top');
  if (!top) return;
  const busyTip = t('sechub.busy_tip', 'Applying change…');
  const refreshTitle = _loading
    ? t('sechub.refreshing_tip', 'Refreshing security summary…')
    : t('sechub.refresh_tip', 'Refresh security posture and checks');
  const scanDisabled = _busy || _loading;
  const scanTitle = _busy
    ? busyTip
    : _loading
      ? t('sechub.refreshing_tip', 'Refreshing security summary…')
      : t('sechub.run_check_tip', 'Run posture check now');
  const exportDisabled = _busy || _loading;
  const statusLine = buildStatusSummary();

  top.innerHTML = String(html`
    <h1 class="sechub-h1" data-i18n="sechub.title">${appTitle()}</h1>
    <p class="sechub-status-line">${statusLine}</p>
    <div class="sechub-top-tools">
      <button
        type="button"
        class="sechub-btn"
        data-sh-act="run-scan"
        title="${scanTitle}"
        ${scanDisabled ? raw('disabled') : raw('')}
      >
        ${svgIcon('shieldOk', 'sechub-svg sechub-svg-sm')}
        <span>${t('sechub.run_check', 'Run check')}</span>
      </button>
      <button
        type="button"
        class="sechub-btn"
        data-sh-act="refresh"
        data-mobile-overflow="1"
        title="${refreshTitle}"
        ${_loading ? raw('disabled') : raw('')}
      >
        ${svgIcon('refresh', 'sechub-svg sechub-svg-sm')}
        <span>${_loading ? t('sechub.refreshing', 'Refreshing…') : t('sechub.refresh', 'Refresh')}</span>
      </button>
      <button
        type="button"
        class="sechub-btn is-small"
        data-sh-act="export-json"
        data-mobile-overflow="1"
        title="${exportDisabled ? busyTip : t('sechub.export_json', 'Export JSON')}"
        ${exportDisabled ? raw('disabled') : raw('')}
      >
        ${svgIcon('download', 'sechub-svg sechub-svg-sm')}
        <span>${t('sechub.export_json', 'Export JSON')}</span>
      </button>
      <button
        type="button"
        class="sechub-btn is-small"
        data-sh-act="export-md"
        data-mobile-overflow="1"
        title="${exportDisabled ? busyTip : t('sechub.export_md', 'Export Markdown')}"
        ${exportDisabled ? raw('disabled') : raw('')}
      >
        ${svgIcon('download', 'sechub-svg sechub-svg-sm')}
        <span>${t('sechub.export_md', 'Export Markdown')}</span>
      </button>
      <button
        type="button"
        class="sechub-btn"
        data-sh-act="open-settings"
        data-mobile-overflow="1"
        title="${t('sechub.open_settings_tip', 'Open advanced Security settings in Settings')}"
      >
        ${svgIcon('settings', 'sechub-svg sechub-svg-sm')}
        <span>${t('sechub.open_settings', 'Settings → Security')}</span>
      </button>
    </div>
  `);
  _overflowBar?.destroy();
  _overflowBar = attachMobileOverflowBar(/** @type {HTMLElement | null} */ (top.querySelector('.sechub-top-tools')));
  syncPhoneHeader(win);
}

function renderVerdictBanner(needs) {
  const p = _data?.posture || {};
  const status = p.status || 'ok';
  const att = Number(p.attention_count || 0);
  const isHealthy = att === 0 && status === 'ok' && needs.length === 0;
  const issueTotal = Math.max(att, needs.length);
  const busyTip = t('sechub.busy_tip', 'Applying change…');

  if (isHealthy) {
    return html`
      <section
        id="sechub-hero"
        class="sechub-verdict is-ok"
        aria-label="${t('sechub.posture_heading', 'Security Posture')}"
      >
        <div class="sechub-circle-ic">${svgIcon('shieldOk')}</div>
        <div class="sechub-verdict-body">
          <div class="sechub-verdict-head">
            <h2 class="sechub-verdict-title">${t('sechub.verdict_healthy_title', 'Everything looks well protected.')}</h2>
            ${statusPill('is-ok', postureLabel('ok'))}
          </div>
          <p class="sechub-verdict-copy">
            ${t('sechub.all_clear', 'No urgent security issues found.')}
            ${' '}
            ${t(
              'sechub.verdict_healthy_summary',
              'Sign-in protection, firewall, ransomware guard, and hardware security are checked.'
            )}
          </p>
        </div>
      </section>
    `;
  }

  const topNeed = needs[0] || null;
  const effectiveStatus = status === 'ok' && needs.length > 0 ? 'warn' : status;
  const isCrit = effectiveStatus === 'attention' || topNeed?.severity === 'crit';
  const toneCls = isCrit ? 'is-crit' : 'is-warn';
  const verdictHeading = t(
    'sechub.verdict_look_title',
    '{count, plural, one {# thing needs a look} other {# things need a look}}',
    { count: issueTotal }
  );
  const attSummary = t(
    'sechub.attention_count',
    '{count, plural, one {# item needs attention} other {# items need attention}}',
    { count: att || issueTotal }
  );

  let primaryAction;
  if (topNeed?.fix) {
    primaryAction = html`<button
      type="button"
      class="sechub-btn is-primary"
      data-sh-fix="${topNeed.fix}"
      title="${_busy ? busyTip : topNeed.fixLabel || t('sechub.fix_now', 'Fix now')}"
      ${_busy ? raw('disabled') : raw('')}
    >
      ${topNeed.fixLabel || t('sechub.fix_now', 'Fix now')}
    </button>`;
  } else if (topNeed?.inlineAct) {
    primaryAction = html`<button
      type="button"
      class="sechub-btn is-primary"
      data-sh-act="${topNeed.inlineAct}"
      title="${_busy ? busyTip : topNeed.inlineLabel}"
      ${_busy ? raw('disabled') : raw('')}
    >
      ${topNeed.inlineLabel}
    </button>`;
  } else if (topNeed?.jump) {
    primaryAction = html`<button type="button" class="sechub-btn is-primary" data-sh-jump="${topNeed.jump}">
      ${topNeed.actionLabel}
    </button>`;
  } else if (topNeed?.actionUrl?.startsWith('https://')) {
    primaryAction = html`<a
      class="sechub-btn is-primary"
      href="${topNeed.actionUrl}"
      target="_blank"
      rel="noopener noreferrer"
    >
      ${topNeed.actionLabel}
    </a>`;
  } else if (topNeed?.actionUrl) {
    primaryAction = html`<button
      type="button"
      class="sechub-btn is-primary"
      data-sh-action-url="${topNeed.actionUrl}"
    >
      ${topNeed.actionLabel}
    </button>`;
  } else {
    primaryAction = html`<button type="button" class="sechub-btn is-primary" data-sh-act="open-settings">
      ${topNeed?.actionLabel || t('sechub.open_in_settings', 'Open in Settings')}
    </button>`;
  }

  return html`
    <section
      id="sechub-hero"
      class="sechub-verdict ${toneCls}"
      aria-label="${t('sechub.posture_heading', 'Security Posture')}"
    >
      <div class="sechub-circle-ic">${svgIcon('shieldAlert')}</div>
      <div class="sechub-verdict-body">
        <div class="sechub-verdict-head">
          <h2 class="sechub-verdict-title">${verdictHeading}</h2>
          ${statusPill(toneCls, postureLabel(effectiveStatus))}
        </div>
        <p class="sechub-verdict-copy">
          <strong>${t('sechub.why_label', 'Why:')}</strong>
          ${' '}
          ${topNeed ? topNeed.why : attSummary}
        </p>
        <p class="sechub-verdict-copy">
          <strong>${t('sechub.what_to_do_label', 'What to do:')}</strong>
          ${' '}
          ${topNeed?.todo || t('sechub.todo_advisor', 'Open Security settings to apply the recommended fix.')}
        </p>
      </div>
      <div class="sechub-verdict-acts">${primaryAction}</div>
    </section>
  `;
}

function renderTrendCard(history) {
  if (!Array.isArray(history)) return '';
  const valid = history.filter((pt) => Number.isFinite(Number(pt?.score)));
  if (valid.length < 2) return '';
  const w = 220;
  const h = 56;
  const padX = 6;
  const padY = 6;
  const scores = valid.map((pt) => Math.max(0, Math.min(100, Number(pt.score))));
  const first = scores[0];
  const last = scores[scores.length - 1];
  const delta = last - first;
  const deltaText = delta > 0 ? `+${formatNumber(delta)}` : formatNumber(delta);
  const deltaCls = delta > 0 ? 'is-ok' : delta < 0 ? 'is-crit' : '';
  const lineTone = last >= 90 ? 'is-ok' : last >= 60 ? 'is-warn' : 'is-crit';

  const coords = scores.map((val, idx) => {
    const x = padX + (idx / (scores.length - 1)) * (w - padX * 2);
    const y = padY + ((100 - val) / 100) * (h - padY * 2);
    return [x.toFixed(1), y.toFixed(1)];
  });
  const polyPoints = coords.map(([x, y]) => `${x},${y}`).join(' ');
  const [lastX, lastY] = coords[coords.length - 1];
  const ariaLabel = t('sechub.trend_aria', 'Score trend from {first} to {last}', {
    first: formatNumber(first),
    last: formatNumber(last),
  });

  return html`<section class="sechub-card" aria-label="${t('sechub.trend_title', 'Posture trend')}">
    <div class="sechub-card-head">
      <h3 class="sechub-card-title">${t('sechub.trend_title', 'Posture trend')}</h3>
      <span class="sechub-trend-delta ${deltaCls}">${deltaText}</span>
    </div>
    <div class="sechub-trend-head">
      <span class="sechub-trend-score">${formatNumber(last)}</span>
      <span class="sechub-item-meta">
        ${t('sechub.trend_points', '{count, plural, one {# check} other {# checks}}', { count: scores.length })}
      </span>
    </div>
    <svg class="sechub-sparkline" viewBox="0 0 ${w} ${h}" role="img" aria-label="${ariaLabel}">
      <line class="sechub-spark-grid" x1="${padX}" y1="${padY}" x2="${w - padX}" y2="${padY}" />
      <line class="sechub-spark-grid" x1="${padX}" y1="${h / 2}" x2="${w - padX}" y2="${h / 2}" />
      <line class="sechub-spark-grid" x1="${padX}" y1="${h - padY}" x2="${w - padX}" y2="${h - padY}" />
      <polyline class="sechub-spark-line ${lineTone}" points="${polyPoints}" />
      <circle class="sechub-spark-dot ${lineTone}" cx="${lastX}" cy="${lastY}" r="3.5" />
    </svg>
    <div class="sechub-trend-foot">
      <span>${valid[0]?.day || ''}</span>
      <span>${valid[valid.length - 1]?.day || ''}</span>
    </div>
  </section>`;
}

function renderScheduleCard(schedule) {
  const sched = schedule || {};
  const busyTip = t('sechub.busy_tip', 'Applying change…');
  const interval = String(sched.interval_hours || 24);
  const options = ['6', '12', '24', '72', '168'];
  if (interval && !options.includes(interval)) {
    options.push(interval);
    options.sort((a, b) => Number(a) - Number(b));
  }
  const isOn = Boolean(sched.enabled);
  const hrsNum = Math.max(1, Number(sched.interval_hours || 24));
  const nextTs = sched.last_run_at ? Number(sched.last_run_at) + hrsNum * 3600 : 0;
  const nextText = isOn
    ? nextTs && nextTs > Date.now() / 1000
      ? t('sechub.sched_next', 'Next: {when}', { when: fmtWhen(nextTs) })
      : t('sechub.sched_due_soon', 'Due soon')
    : '';
  return html`<section class="sechub-card sechub-fold-card" aria-label="${t('sechub.sched_summary', 'Scheduled checks')}">
    <details class="sechub-details">
      <summary class="sechub-sched-summary">
        <span class="sechub-sched-title">${t('sechub.sched_summary', 'Scheduled checks')}</span>
        <span class="sechub-sched-meta">
          ${statusPill(isOn ? 'is-ok' : 'is-muted', isOn ? t('sechub.state_on', 'On') : t('sechub.state_off', 'Off'))}
          ${nextText ? html`<span class="sechub-item-meta">${nextText}</span>` : ''}
        </span>
      </summary>
      <div class="sechub-details-body">
        <form id="sechub-schedule-form" class="sechub-sched-form">
          <label class="sechub-check-row">
            <input type="checkbox" name="enabled" ${sched.enabled ? raw('checked') : raw('')} />
            <span>${t('sechub.sched_enable', 'Run automatic checks')}</span>
          </label>
          <label class="sechub-field">
            <span class="sechub-label">${t('sechub.sched_interval', 'Interval')}</span>
            <select class="sechub-select" name="interval_hours">
              ${options.map(
                (hrs) => html`<option value="${hrs}" ${interval === hrs ? raw('selected') : raw('')}>
                  ${t('sechub.sched_every_h', 'Every {hours}h', { hours: hrs })}
                </option>`
              )}
            </select>
          </label>
          <label class="sechub-check-row">
            <input type="checkbox" name="notify_on_drop" ${sched.notify_on_drop !== false ? raw('checked') : raw('')} />
            <span>${t('sechub.sched_notify', 'Alert on score drop')}</span>
          </label>
          <span class="sechub-item-meta">
            ${t('sechub.sched_last', 'Last run')}: ${fmtWhen(sched.last_run_at)}
          </span>
          <button
            type="submit"
            class="sechub-btn is-small"
            title="${_busy ? busyTip : t('sechub.sched_save', 'Save schedule')}"
            ${_busy ? raw('disabled') : raw('')}
          >
            ${t('sechub.sched_save', 'Save schedule')}
          </button>
        </form>
      </div>
    </details>
  </section>`;
}

function renderAdvisorCheckItem(c) {
  const badge = advisorCheckBadge(c);
  const titleText = checkTitle(c);
  const detailText = checkWhy(c);
  const issueDesc = !c.passed && !c.suppressed ? advisorIssueDescription(c) : '';
  const aUrl = !c.passed ? effectiveActionUrl(c) : '';
  const isRgOff = !c.passed && c.id === 'ransomware_guard_off';
  const busyTip = t('sechub.busy_tip', 'Applying change…');
  const cid = String(c.id || '');
  const canSnooze = !c.passed && !c.suppressed && cid && cid !== 'default_password';
  const drawerOpen = canSnooze && _snoozeOpenId === cid;

  if (c.suppressed) {
    const sup = c.suppression || {};
    const expText = sup.until
      ? t('sechub.expires_at', 'Until {when}', { when: fmtWhen(sup.until) })
      : t('sechub.permanent', 'Permanent');
    return html`<li class="sechub-list-item sechub-check-item sechub-check-suppressed">
      <div class="sechub-check-top">
        <div class="sechub-item-main">
          <span class="sechub-item-title">${titleText}</span>
          <span class="sechub-item-meta">${[sup.reason, expText].filter(Boolean).join(' · ')}</span>
        </div>
        ${statusPill(badge.cls, badge.label)}
      </div>
      <div class="sechub-check-acts">
        <button
          type="button"
          class="sechub-btn is-small"
          data-sh-unsnooze="${cid}"
          title="${_busy ? busyTip : t('sechub.resume_check', 'Resume check')}"
          ${_busy ? raw('disabled') : raw('')}
        >
          ${t('sechub.resume_check', 'Resume check')}
        </button>
      </div>
    </li>`;
  }

  return html`<li class="sechub-list-item sechub-check-item">
    <div class="sechub-check-top">
      <div class="sechub-item-main">
        <span class="sechub-item-title">${titleText}</span>
        ${detailText ? html`<span class="sechub-item-meta">${detailText}</span>` : ''}
        ${issueDesc && issueDesc !== detailText ? html`<span class="sechub-check-desc">${issueDesc}</span>` : ''}
        ${!c.passed && c.remediation ? html`<span class="sechub-check-remediation">${c.remediation}</span>` : ''}
      </div>
      ${statusPill(badge.cls, badge.label)}
    </div>
    ${
      !c.passed && (c.fix || isRgOff || aUrl || canSnooze)
        ? html`<div class="sechub-check-acts">
            ${
              c.fix
                ? html`<button
                    type="button"
                    class="sechub-btn is-small"
                    data-sh-fix="${c.fix}"
                    title="${_busy ? busyTip : c.fix_label || t('sechub.fix_now', 'Fix now')}"
                    ${_busy ? raw('disabled') : raw('')}
                  >
                    ${c.fix_label || t('sechub.fix_now', 'Fix now')}
                  </button>`
                : ''
            }
            ${
              isRgOff
                ? html`<button
                    type="button"
                    class="sechub-btn is-small is-primary"
                    data-sh-act="rg-enable"
                    title="${_busy ? busyTip : t('sechub.rg_turn_on', 'Turn on guard')}"
                    ${_busy ? raw('disabled') : raw('')}
                  >
                    ${t('sechub.rg_turn_on', 'Turn on guard')}
                  </button>`
                : ''
            }
            ${aUrl ? renderActionUrlControl(aUrl) : ''}
            ${
              canSnooze
                ? html`<button
                    type="button"
                    class="sechub-btn is-small"
                    data-sh-snooze-toggle="${cid}"
                    title="${_busy ? busyTip : t('sechub.snooze', 'Snooze')}"
                    ${_busy ? raw('disabled') : raw('')}
                  >
                    ${t('sechub.snooze', 'Snooze')}
                  </button>`
                : ''
            }
          </div>`
        : ''
    }
    ${
      drawerOpen
        ? html`<div class="sechub-snooze-drawer">
            <div class="sechub-snooze-row">
              <div class="sechub-seg-group" role="group" aria-label="${t('sechub.snooze', 'Snooze')}">
                <button
                  type="button"
                  class="sechub-seg ${_snoozeDays === '7' ? 'is-active' : ''}"
                  data-sh-snooze-days="7"
                  aria-pressed="${_snoozeDays === '7' ? 'true' : 'false'}"
                >
                  ${t('sechub.snooze_7d', '7 days')}
                </button>
                <button
                  type="button"
                  class="sechub-seg ${_snoozeDays === '30' ? 'is-active' : ''}"
                  data-sh-snooze-days="30"
                  aria-pressed="${_snoozeDays === '30' ? 'true' : 'false'}"
                >
                  ${t('sechub.snooze_30d', '30 days')}
                </button>
                <button
                  type="button"
                  class="sechub-seg ${_snoozeDays === '' ? 'is-active' : ''}"
                  data-sh-snooze-days=""
                  aria-pressed="${_snoozeDays === '' ? 'true' : 'false'}"
                >
                  ${t('sechub.snooze_accept', 'Accept risk')}
                </button>
              </div>
              <input
                type="text"
                class="sechub-input sechub-snooze-input"
                data-sh-snooze-reason="1"
                value="${_snoozeReason}"
                placeholder="${t('sechub.snooze_reason_ph', 'Reason (optional)')}"
                aria-label="${t('sechub.snooze_reason_ph', 'Reason (optional)')}"
                maxlength="240"
              />
            </div>
            <div class="sechub-check-acts">
              <button
                type="button"
                class="sechub-btn is-small is-primary"
                data-sh-snooze-submit="${cid}"
                title="${_busy ? busyTip : t('sechub.snooze_confirm', 'Confirm')}"
                ${_busy ? raw('disabled') : raw('')}
              >
                ${t('sechub.snooze_confirm', 'Confirm')}
              </button>
              <button type="button" class="sechub-btn is-small" data-sh-snooze-cancel="1">
                ${t('sechub.cancel', 'Cancel')}
              </button>
            </div>
          </div>`
        : ''
    }
  </li>`;
}

function renderOverviewTab() {
  const p = _data?.posture || {};
  const ov = _data?.overview || {};
  const advisor = ov.advisor || {};
  const baseline = advisor.baseline === 'strict' ? 'strict' : 'home';
  const checks = Array.isArray(advisor.checks) ? advisor.checks : [];
  const alerts = Array.isArray(ov.alerts) ? ov.alerts : [];
  const updates = ov.updates || {};
  const mfaRoles = Array.isArray(ov.mfa_required_roles) ? ov.mfa_required_roles : [];
  const history = Array.isArray(ov.history) ? ov.history : [];
  const schedule = ov.schedule || {};
  const busyTip = t('sechub.busy_tip', 'Applying change…');

  const rg = _data?.ransomware?.guard || {};
  const mw = _data?.malware?.scanner || {};
  const quarantine = Array.isArray(mw.quarantine) ? mw.quarantine : [];
  const net = _data?.network || {};
  const fw = net.firewall || {};
  const blocks = Array.isArray(net.ip_blocks) ? net.ip_blocks : [];
  const portsInfo = net.listening_ports || {};
  const hwWrap = _data?.hardware || {};
  const host = hwWrap.host || {};
  const sbStatus = hwWrap.secure_boot_status || 'off';
  const ascan = hwWrap.app_scan || {};
  const apps = Array.isArray(ascan.apps) ? ascan.apps : [];
  const seriousApps = apps.filter((a) => a.serious);

  const needs = buildNeedsList();
  const score = p.score !== undefined ? formatNumber(p.score) : '—';
  const grade = p.grade || '';

  const checkCountText = t('sechub.checks_count', '{count, plural, one {# check} other {# checks}}', {
    count: checks.length,
  });

  const activeFailed = checks.filter((c) => c && c.passed === false && !c.suppressed);
  const suppressedChecks = checks.filter((c) => c && c.passed === false && c.suppressed);
  const passedChecks = checks.filter((c) => c && c.passed !== false);

  const checksHtml = checks.length
    ? html`
        ${
          activeFailed.length || suppressedChecks.length
            ? html`<ul class="sechub-list">
                ${activeFailed.map((c) => renderAdvisorCheckItem(c))}
                ${suppressedChecks.map((c) => renderAdvisorCheckItem(c))}
              </ul>`
            : ''
        }
        ${
          passedChecks.length
            ? html`<details class="sechub-details">
                <summary>
                  ${t('sechub.passed_fold', 'Passed checks ({count})', { count: formatNumber(passedChecks.length) })}
                </summary>
                <div class="sechub-details-body">
                  <ul class="sechub-list">
                    ${passedChecks.map((c) => renderAdvisorCheckItem(c))}
                  </ul>
                </div>
              </details>`
            : ''
        }
      `
    : html`<p class="sechub-empty">${t('sechub.no_checks', 'No Security Advisor checks reported yet.')}</p>`;

  const alertsHtml = alerts.length
    ? html`<ul class="sechub-list">
        ${alerts.map(
          (ev) => html`<li class="sechub-list-item">
            <div class="sechub-item-main">
              <span class="sechub-item-title">${ev.label || ev.event_type}</span>
              <span class="sechub-item-meta">
                ${[ev.actor_username, ev.actor_ip, fmtWhen(ev.timestamp)].filter(Boolean).join(' · ')}
              </span>
            </div>
            ${statusPill(statusPillClass(ev.level || ev.status), ev.status || ev.level)}
          </li>`
        )}
      </ul>`
    : html`<p class="sechub-empty">${t('sechub.no_alerts', 'No recent security alerts.')}</p>`;

  const needsSection = needs.length
    ? html`<section class="sechub-card" aria-label="${t('sechub.needs_look_heading', 'Needs a look')}">
        <div class="sechub-card-head">
          <div class="sechub-card-title-row">
            <h3 class="sechub-card-title">${t('sechub.needs_look_heading', 'Needs a look')}</h3>
            <span class="sechub-count-chip">${formatNumber(needs.length)}</span>
          </div>
        </div>
        <div class="sechub-needs">
          ${needs.map(
            (item) => html`<article class="sechub-need is-${item.severity}">
              <div class="sechub-circle-ic is-sm">${svgIcon(item.icon)}</div>
              <div class="sechub-need-body">
                <div class="sechub-need-head">
                  <h4 class="sechub-need-title">${item.title}</h4>
                  ${statusPill(item.severity === 'crit' ? 'is-crit' : 'is-warn', item.tag)}
                </div>
                <p class="sechub-need-line">
                  <strong>${t('sechub.why_label', 'Why:')}</strong> ${item.why}
                </p>
                ${item.desc ? html`<p class="sechub-need-line sechub-need-desc">${item.desc}</p>` : ''}
                <p class="sechub-need-line">
                  <strong>${t('sechub.what_to_do_label', 'What to do:')}</strong> ${item.todo}
                </p>
              </div>
              <div class="sechub-need-acts">
                ${
                  item.firstUrl
                    ? html`<button type="button" class="sechub-btn" data-sh-action-url="${item.firstUrl}">
                        ${actionUrlLabel(item.firstUrl)}
                      </button>`
                    : ''
                }
                ${
                  item.fix
                    ? html`<button
                        type="button"
                        class="sechub-btn"
                        data-sh-fix="${item.fix}"
                        title="${_busy ? busyTip : item.fixLabel || t('sechub.fix_now', 'Fix now')}"
                        ${_busy ? raw('disabled') : raw('')}
                      >
                        ${item.fixLabel || t('sechub.fix_now', 'Fix now')}
                      </button>`
                    : item.inlineAct
                      ? html`<button
                          type="button"
                          class="sechub-btn is-primary"
                          data-sh-act="${item.inlineAct}"
                          title="${_busy ? busyTip : item.inlineLabel}"
                          ${_busy ? raw('disabled') : raw('')}
                        >
                          ${item.inlineLabel}
                        </button>`
                      : item.jump
                        ? html`<button type="button" class="sechub-btn" data-sh-jump="${item.jump}">
                          ${item.actionLabel}
                        </button>`
                        : item.actionUrl?.startsWith('https://')
                          ? html`<a
                            class="sechub-btn"
                            href="${item.actionUrl}"
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            ${item.actionLabel}
                          </a>`
                          : item.actionUrl
                            ? html`<button type="button" class="sechub-btn" data-sh-action-url="${item.actionUrl}">
                              ${item.actionLabel}
                            </button>`
                            : html`<button type="button" class="sechub-btn" data-sh-act="open-settings">
                              ${item.actionLabel}
                            </button>`
                }
                ${
                  item.actionUrl && (item.fix || item.inlineAct)
                    ? renderActionUrlControl(item.actionUrl)
                    : item.jump
                      ? html`<button type="button" class="sechub-link" data-sh-act="open-settings">
                          <span>${t('sechub.open_in_settings', 'Open in Settings')}</span>
                          <span aria-hidden="true">›</span>
                        </button>`
                      : ''
                }
              </div>
            </article>`
          )}
        </div>
      </section>`
    : '';

  const rgTone = rg.frozen ? 'is-crit' : rg.enabled ? 'is-ok' : 'is-muted';
  const rgStateLabel = rg.frozen
    ? t('sechub.rg_state_frozen', 'Frozen')
    : rg.enabled
      ? t('sechub.posture_ok', 'Protected')
      : t('sechub.area_off', 'Turned off');
  const rgSub = rg.frozen
    ? rg.reason || t('sechub.rg_frozen_title', 'Shares are frozen due to suspected ransomware')
    : rg.enabled
      ? t('sechub.rg_canaries_count', '{count, plural, one {# canary file} other {# canary files}}', {
          count: Number(rg.canary_count || 0),
        })
      : t('sechub.area_rg_off', 'Not watching shares for rapid edits or canary traps');

  const mwTone = quarantine.length ? 'is-crit' : mw.enabled ? (mw.ready ? 'is-ok' : 'is-warn') : 'is-muted';
  const mwStateLabel = quarantine.length
    ? t('sechub.posture_attention', 'Action needed')
    : mw.enabled
      ? t('sechub.posture_ok', 'Protected')
      : t('sechub.area_off', 'Turned off');
  const mwSub = quarantine.length
    ? t('sechub.mw_q_count', '{count, plural, one {# quarantined file} other {# quarantined files}}', {
        count: quarantine.length,
      })
    : mw.enabled
      ? t(
          'sechub.area_mw_clean',
          '{count, plural, one {# file scanned, all clean} other {# files scanned, all clean}}',
          {
            count: Number(mw.scanned || 0),
          }
        )
      : t('sechub.area_mw_off', 'Incoming files are not being scanned');

  const netTone = fw.trial || blocks.length ? 'is-warn' : fw.enabled ? 'is-ok' : 'is-muted';
  const netStateLabel = fw.trial
    ? t('sechub.posture_warn', 'Needs review')
    : fw.enabled
      ? t('sechub.posture_ok', 'Protected')
      : t('sechub.area_off', 'Turned off');
  const netSub = [
    `${t('sechub.fw_title', 'Host Firewall')}: ${fw.enabled ? t('sechub.state_on', 'On') : t('sechub.state_off', 'Off')}`,
    t('sechub.blocks_count', '{count, plural, one {# blocked IP} other {# blocked IPs}}', { count: blocks.length }),
  ].join(' · ');

  const hwTone = seriousApps.some((a) => a.kev)
    ? 'is-crit'
    : seriousApps.length || sbStatus === 'waiting'
      ? 'is-warn'
      : host.tpm_present
        ? 'is-ok'
        : 'is-muted';
  const hwStateLabel =
    seriousApps.length || sbStatus === 'waiting'
      ? t('sechub.posture_warn', 'Needs review')
      : t('sechub.posture_ok', 'Protected');
  const hwSub = [
    host.tpm_present
      ? `${t('sechub.hw_tpm', 'TPM 2.0')}${host.tpm_version ? ` ${host.tpm_version}` : ''}`
      : t('sechub.hw_trust_standard', 'Standard'),
    seriousApps.length
      ? t(
          'sechub.ascan_serious_count',
          '{count, plural, one {# app has fixable serious findings} other {# apps have fixable serious findings}}',
          { count: seriousApps.length }
        )
      : t('sechub.ascan_none', 'No apps have fixable serious vulnerabilities.'),
  ].join(' · ');

  const updateStatePill = updates.failed
    ? statusPill('is-crit', t('sechub.updates_failed', 'Install failed'))
    : updates.restart_needed
      ? statusPill('is-warn', t('sechub.updates_restart', 'Restart needed'))
      : updates.on
        ? statusPill('is-ok', t('sechub.state_on', 'On'))
        : statusPill('is-muted', t('sechub.state_off', 'Off'));

  const hwTrustVal =
    sbStatus === 'waiting'
      ? t('sechub.hw_trust_pending', 'Pending')
      : host.tpm_present
        ? t('sechub.hw_tpm', 'TPM 2.0')
        : t('sechub.hw_trust_standard', 'Standard');
  const hwTrustCls = sbStatus === 'waiting' ? 'is-warn' : host.tpm_present ? 'is-ok' : '';

  const openPortsCount = Number(portsInfo.exposed_count || 0);

  const allClear = needs.length === 0;
  const areasCard = html`<section class="sechub-card" aria-label="${t('sechub.areas_heading', 'Protection areas')}">
          <div class="sechub-card-head">
            <div class="sechub-card-head-left">
              <h3 class="sechub-card-title">${t('sechub.areas_heading', 'Protection areas')}</h3>
              <p class="sechub-card-sub">
                ${t('sechub.areas_sub', 'Open any area to inspect its status or change how it protects your Kiboto.')}
              </p>
            </div>
          </div>
          <div class="sechub-areas-grid">
            <button type="button" class="sechub-area-tile ${rgTone}" data-sh-jump="ransomware">
              <span class="sechub-circle-ic is-sm">${svgIcon('lock')}</span>
              <span class="sechub-area-main">
                <span class="sechub-area-title">${t('sechub.tab_ransomware', 'Ransomware Guard')}</span>
                <span class="sechub-area-meta">
                  <span class="sechub-area-state">
                    <span class="sechub-dot" aria-hidden="true"></span>${rgStateLabel}
                  </span>
                  <span>· ${rgSub}</span>
                </span>
              </span>
              <span class="sechub-area-chev" aria-hidden="true">›</span>
            </button>

            <button type="button" class="sechub-area-tile ${mwTone}" data-sh-jump="malware">
              <span class="sechub-circle-ic is-sm">${svgIcon('scan')}</span>
              <span class="sechub-area-main">
                <span class="sechub-area-title">${t('sechub.tab_malware', 'Malware & Quarantine')}</span>
                <span class="sechub-area-meta">
                  <span class="sechub-area-state">
                    <span class="sechub-dot" aria-hidden="true"></span>${mwStateLabel}
                  </span>
                  <span>· ${mwSub}</span>
                </span>
              </span>
              <span class="sechub-area-chev" aria-hidden="true">›</span>
            </button>

            <button type="button" class="sechub-area-tile ${netTone}" data-sh-jump="network">
              <span class="sechub-circle-ic is-sm">${svgIcon('net')}</span>
              <span class="sechub-area-main">
                <span class="sechub-area-title">${t('sechub.tab_network', 'Network & Access')}</span>
                <span class="sechub-area-meta">
                  <span class="sechub-area-state">
                    <span class="sechub-dot" aria-hidden="true"></span>${netStateLabel}
                  </span>
                  <span>· ${netSub}</span>
                </span>
              </span>
              <span class="sechub-area-chev" aria-hidden="true">›</span>
            </button>

            <button type="button" class="sechub-area-tile ${hwTone}" data-sh-jump="hardware">
              <span class="sechub-circle-ic is-sm">${svgIcon('chip')}</span>
              <span class="sechub-area-main">
                <span class="sechub-area-title">${t('sechub.tab_hardware', 'Apps & Hardware')}</span>
                <span class="sechub-area-meta">
                  <span class="sechub-area-state">
                    <span class="sechub-dot" aria-hidden="true"></span>${hwStateLabel}
                  </span>
                  <span>· ${hwSub}</span>
                </span>
              </span>
              <span class="sechub-area-chev" aria-hidden="true">›</span>
            </button>
          </div>
        </section>`;
  const updatesCard = html`<section class="sechub-card" aria-label="${t('sechub.updates_title', 'OS Security Updates')}">
          <div class="sechub-card-head">
            <h3 class="sechub-card-title">${t('sechub.updates_title', 'OS Security Updates')}</h3>
            ${updateStatePill}
          </div>
          <div class="sechub-kv-grid">
            <div class="sechub-kv">
              <span class="sechub-kv-label">${t('sechub.updates_auto', 'Automatic fixes')}</span>
              <span class="sechub-kv-val">
                ${updates.on ? t('sechub.state_enabled', 'Enabled') : t('sechub.state_disabled', 'Disabled')}
              </span>
            </div>
            <div class="sechub-kv">
              <span class="sechub-kv-label">${t('sechub.updates_last', 'Last checked')}</span>
              <span class="sechub-kv-val">${fmtWhen(updates.last)}</span>
            </div>
            <div class="sechub-kv">
              <span class="sechub-kv-label">${t('sechub.mfa_roles_label', 'Two-step required for')}</span>
              <span class="sechub-kv-val">
                ${mfaRoles.length ? mfaRoles.join(', ') : t('sechub.mfa_optional', 'Optional')}
              </span>
            </div>
            <div class="sechub-kv">
              <span class="sechub-kv-label">${t('sechub.advisor_evaluated', 'Last evaluated')}</span>
              <span class="sechub-kv-val">${fmtWhen(advisor.evaluated_at)}</span>
            </div>
          </div>
          ${
            updates.restart_needed
              ? html`<div class="sechub-banner">
                  <div>
                    <p class="sechub-banner-title">
                      ${t('sechub.updates_restart_title', 'Restart to finish security updates')}
                    </p>
                    <p class="sechub-banner-desc">${(updates.restart_packages || []).join(', ')}</p>
                  </div>
                  <button type="button" class="sechub-btn" data-sh-action-url="${restartUrl()}">
                    ${actionUrlLabel(restartUrl())}
                  </button>
                </div>`
              : ''
          }
          ${
            updates.kernel_without_zfs
              ? html`<div class="sechub-banner">
                  <div>
                    <p class="sechub-banner-title">
                      ${t('sechub.updates_kernel_wait', 'Kernel waiting for ZFS support')}
                    </p>
                    <p class="sechub-banner-desc sechub-mono">${updates.kernel_without_zfs}</p>
                  </div>
                </div>`
              : ''
          }
        </section>`;
  const advisorCard = html`<section class="sechub-card" aria-label="${t('sechub.advisor_title', 'Security Advisor Checks')}">
          <div class="sechub-card-head">
            <div class="sechub-card-title-row">
              <h3 class="sechub-card-title">${t('sechub.advisor_title', 'Security Advisor Checks')}</h3>
              <span class="sechub-count-chip">${checkCountText}</span>
            </div>
            <div class="sechub-advisor-head-tools">
              <div class="sechub-seg-group" role="group" aria-label="${t('sechub.baseline_aria', 'Security baseline')}">
                <button
                  type="button"
                  class="sechub-seg ${baseline === 'home' ? 'is-active' : ''}"
                  data-sh-baseline="home"
                  aria-pressed="${baseline === 'home' ? 'true' : 'false'}"
                  title="${_busy ? busyTip : t('sechub.baseline_home', 'Home')}"
                  ${_busy ? raw('disabled') : raw('')}
                >
                  ${t('sechub.baseline_home', 'Home')}
                </button>
                <button
                  type="button"
                  class="sechub-seg ${baseline === 'strict' ? 'is-active' : ''}"
                  data-sh-baseline="strict"
                  aria-pressed="${baseline === 'strict' ? 'true' : 'false'}"
                  title="${_busy ? busyTip : t('sechub.baseline_strict', 'Work / Strict')}"
                  ${_busy ? raw('disabled') : raw('')}
                >
                  ${t('sechub.baseline_strict', 'Work / Strict')}
                </button>
              </div>
              <span
                class="sechub-pill is-muted sechub-mono"
                aria-label="${t('sechub.score_aria', 'Security score')}"
              >
                ${score}${grade ? ` ${grade}` : ''}
              </span>
            </div>
          </div>
          ${checksHtml}
        </section>`;
  const alertsCard = html`<section class="sechub-card" aria-label="${t('sechub.alerts_title', 'Recent Security Alerts')}">
          <div class="sechub-card-head">
            <h3 class="sechub-card-title">${t('sechub.alerts_title', 'Recent Security Alerts')}</h3>
          </div>
          ${alertsHtml}
        </section>`;
  const glanceCard = html`<section class="sechub-card" aria-label="${t('sechub.glance_title', 'At a glance')}">
          <div class="sechub-card-head">
            <h3 class="sechub-card-title">${t('sechub.glance_title', 'At a glance')}</h3>
          </div>
          <ul class="sechub-glance-grid">
            <li class="sechub-glance-item ${blocks.length ? 'is-warn' : ''}">
              <span class="sechub-glance-val">${formatNumber(blocks.length)}</span>
              <span class="sechub-glance-label">${t('sechub.glance_blocked_ips', 'Blocked IPs')}</span>
            </li>
            <li class="sechub-glance-item ${openPortsCount ? 'is-warn' : ''}">
              <span class="sechub-glance-val">${formatNumber(openPortsCount)}</span>
              <span class="sechub-glance-label">${t('sechub.glance_open_ports', 'Open ports')}</span>
            </li>
            <li class="sechub-glance-item ${quarantine.length ? 'is-crit' : ''}">
              <span class="sechub-glance-val">${formatNumber(quarantine.length)}</span>
              <span class="sechub-glance-label">${t('sechub.glance_quarantined', 'Quarantined files')}</span>
            </li>
            <li class="sechub-glance-item ${hwTrustCls}">
              <span class="sechub-glance-val">${hwTrustVal}</span>
              <span class="sechub-glance-label">${t('sechub.glance_hw_trust', 'Hardware trust')}</span>
            </li>
          </ul>
        </section>`;
  const watchesCard = html`<section class="sechub-card" aria-label="${t('sechub.watches_title', 'What Security watches')}">
          <div class="sechub-card-head">
            <h3 class="sechub-card-title">${t('sechub.watches_title', 'What Security watches')}</h3>
          </div>
          <ul class="sechub-watches-list">
            <li>
              ${svgIcon('check', 'sechub-svg sechub-watches-ic')}
              <span>${t('sechub.watch_rg', 'Canary traps and sudden file renames without waking sleeping drives.')}</span>
            </li>
            <li>
              ${svgIcon('check', 'sechub-svg sechub-watches-ic')}
              <span>${t('sechub.watch_mw', 'Incoming uploads and phone inbox files for malware.')}</span>
            </li>
            <li>
              ${svgIcon('check', 'sechub-svg sechub-watches-ic')}
              <span>${t('sechub.watch_net', 'Firewall rules, blocked IP addresses, listening ports, and failed sign-ins.')}</span>
            </li>
            <li>
              ${svgIcon('check', 'sechub-svg sechub-watches-ic')}
              <span>${t('sechub.watch_hw', 'TPM, Secure Boot, OS updates, and container security advisories.')}</span>
            </li>
          </ul>
          <div class="sechub-rail-foot">
            <button
              type="button"
              class="sechub-link"
              data-sh-act="open-settings"
              title="${t('sechub.open_settings_tip', 'Open advanced Security settings in Settings')}"
            >
              <span>${t('sechub.security_settings_link', 'Security settings')}</span>
              <span aria-hidden="true">›</span>
            </button>
          </div>
        </section>`;

  if (allClear) {
    const nextTs = Number(schedule.next_run_ts || 0);
    const nextCheckVal = schedule.enabled
      ? nextTs && nextTs > Date.now() / 1000
        ? fmtWhen(nextTs)
        : t('sechub.sched_due_soon', 'Due soon')
      : t('sechub.state_off', 'Off');
    const auditMeta = [
      score !== '—' ? `${score}${grade ? ` ${grade}` : ''}` : '',
      passedChecks.length
        ? t('sechub.passed_fold', 'Passed checks ({count})', { count: formatNumber(passedChecks.length) })
        : '',
    ]
      .filter(Boolean)
      .join(' · ');

    return html`
      ${renderVerdictBanner(needs)}
      <div class="sechub-calm-stack">
        ${areasCard}

        <section class="sechub-card sechub-calm-foot" aria-label="${t('sechub.updates_title', 'OS Security Updates')}">
          <div class="sechub-calm-foot-row">
            <div class="sechub-calm-foot-item">
              <span class="sechub-kv-label">${t('sechub.updates_title', 'OS Security Updates')}</span>
              <span class="sechub-calm-foot-val">${updateStatePill} <span class="sechub-item-meta">${fmtWhen(updates.last)}</span></span>
            </div>
            <div class="sechub-calm-foot-item">
              <span class="sechub-kv-label">${t('sechub.sched_summary', 'Scheduled checks')}</span>
              <span class="sechub-calm-foot-val">${nextCheckVal}</span>
            </div>
            <div class="sechub-calm-foot-item">
              <span class="sechub-kv-label">${t('sechub.mfa_roles_label', 'Two-step required for')}</span>
              <span class="sechub-calm-foot-val">${mfaRoles.length ? mfaRoles.join(', ') : t('sechub.mfa_optional', 'Optional')}</span>
            </div>
          </div>
          ${
            updates.restart_needed
              ? html`<div class="sechub-banner">
                  <div>
                    <p class="sechub-banner-title">${t('sechub.updates_restart_title', 'Restart to finish security updates')}</p>
                    <p class="sechub-banner-desc">${(updates.restart_packages || []).join(', ')}</p>
                  </div>
                  <button type="button" class="sechub-btn" data-sh-action-url="${restartUrl()}">
                    ${actionUrlLabel(restartUrl())}
                  </button>
                </div>`
              : ''
          }
          ${
            updates.kernel_without_zfs
              ? html`<div class="sechub-banner">
                  <div>
                    <p class="sechub-banner-title">${t('sechub.updates_kernel_wait', 'Kernel waiting for ZFS support')}</p>
                    <p class="sechub-banner-desc sechub-mono">${updates.kernel_without_zfs}</p>
                  </div>
                </div>`
              : ''
          }
        </section>

        ${renderExposureMapCard(net.exposure_map)}

        <details class="sec-audit-fold" id="sechub-audit-fold"${_auditFoldOpen ? raw(' open') : raw('')}>
          <summary class="sec-audit-fold-summary">
            <span class="sec-audit-fold-title">${t('sechub.show_full_audit', 'Show full security audit')}</span>
            ${auditMeta ? html`<span class="sec-audit-fold-meta sechub-mono">${auditMeta}</span>` : ''}
          </summary>
          <div class="sec-audit-fold-body sechub-overview-grid">
            <div class="sechub-main">
              ${advisorCard}
              ${alertsCard}
            </div>
            <aside class="sechub-rail" aria-label="${t('sechub.quick_actions_title', 'Policy & Quick Actions')}">
              ${renderTrendCard(history)}
              ${glanceCard}
              ${renderScheduleCard(schedule)}
              ${watchesCard}
            </aside>
          </div>
        </details>
      </div>
    `;
  }

  return html`
    ${renderVerdictBanner(needs)}

    <div class="sechub-overview-grid">
      <div class="sechub-main">
        ${needsSection}
        ${areasCard}
        ${renderExposureMapCard(net.exposure_map)}
        ${updatesCard}
        ${advisorCard}
        ${alertsCard}
      </div>

      <aside class="sechub-rail" aria-label="${t('sechub.quick_actions_title', 'Policy & Quick Actions')}">
        ${renderTrendCard(history)}
        ${glanceCard}
        ${renderScheduleCard(schedule)}
        ${watchesCard}
      </aside>
    </div>
  `;
}

function renderRansomwareTab() {
  const rg = _data?.ransomware?.guard || {};
  const events = Array.isArray(_data?.ransomware?.events) ? _data.ransomware.events : [];
  const snapshots = (Array.isArray(rg.snapshots) ? rg.snapshots : []).map(formatGuardSnapshot).filter(Boolean);
  const canaryText = t('sechub.rg_canaries_count', '{count, plural, one {# canary file} other {# canary files}}', {
    count: Number(rg.canary_count || 0),
  });
  const busyTip = t('sechub.busy_tip', 'Applying change…');

  const frozenBanner = rg.frozen
    ? html`<div class="sechub-banner is-crit" role="alert">
        <div>
          <p class="sechub-banner-title">
            ${t('sechub.rg_frozen_title', 'Shares are frozen due to suspected ransomware')}
          </p>
          <p class="sechub-banner-desc">
            ${[rg.reason, formatGuardSource(rg.source), rg.frozen_at ? fmtWhen(rg.frozen_at) : '']
              .filter(Boolean)
              .join(' · ')}
          </p>
        </div>
        <button
          type="button"
          class="sechub-btn is-danger"
          data-sh-act="rg-unfreeze"
          title="${_busy ? busyTip : t('sechub.rg_unfreeze_tip', 'Lift the write freeze and restore normal share access')}"
          ${_busy ? raw('disabled') : raw('')}
        >
          ${t('sechub.rg_unfreeze', 'Unfreeze writes')}
        </button>
      </div>`
    : '';

  const eventsHtml = events.length
    ? html`<ul class="sechub-list">
        ${events.map(
          (ev) => html`<li class="sechub-list-item">
            <div class="sechub-item-main">
              <span class="sechub-item-title">${ev.label || ev.event_type}</span>
              <span class="sechub-item-meta">
                ${[ev.actor_username, ev.actor_ip, fmtWhen(ev.timestamp)].filter(Boolean).join(' · ')}
              </span>
            </div>
            ${statusPill(statusPillClass(ev.level || ev.status), ev.status || ev.level)}
          </li>`
        )}
      </ul>`
    : html`<p class="sechub-empty">${t('sechub.rg_no_events', 'No ransomware guard events recorded.')}</p>`;

  const rgPillCls = rg.frozen ? 'is-crit' : rg.enabled ? 'is-ok' : 'is-muted';
  const rgPillText = rg.frozen
    ? t('sechub.rg_state_frozen', 'Frozen')
    : rg.enabled
      ? t('sechub.state_active', 'Active')
      : t('sechub.state_off', 'Off');

  return html`
    ${frozenBanner}
    <section class="sechub-card" aria-label="${t('sechub.tab_ransomware', 'Ransomware Guard')}">
      <div class="sechub-card-head">
        <div class="sechub-card-head-left">
          <h2 class="sechub-card-title">${t('sechub.tab_ransomware', 'Ransomware Guard')}</h2>
          <p class="sechub-card-sub">
            ${t(
              'sechub.rg_desc',
              'Monitors canary files and rapid renames or deletes without waking sleeping drives, freezing writable shares if ransomware is detected.'
            )}
          </p>
        </div>
        ${statusPill(rgPillCls, rgPillText)}
      </div>

      <div class="sechub-kv-grid">
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.rg_watch_mode', 'Watch mode')}</span>
          <span class="sechub-kv-val sechub-mono">${rg.watch_mode || 'off'}</span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.rg_canaries_label', 'Canary traps')}</span>
          <span class="sechub-kv-val">${canaryText}</span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.rg_rename_limit', 'Rename/delete threshold')}</span>
          <span class="sechub-kv-val sechub-mono">${formatNumber(rg.rename_delete_limit || 0)}</span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.rg_suspicious_limit', 'Suspicious extension limit')}</span>
          <span class="sechub-kv-val sechub-mono">${formatNumber(rg.suspicious_limit || 0)}</span>
        </div>
      </div>

      <div class="sechub-btn-row">
        <button
          type="button"
          class="sechub-btn ${rg.enabled ? 'is-danger' : 'is-primary'}"
          data-sh-act="${rg.enabled ? 'rg-disable' : 'rg-enable'}"
          title="${_busy ? busyTip : t('sechub.rg_toggle_tip', 'Turn Ransomware Guard on or off')}"
          ${_busy ? raw('disabled') : raw('')}
        >
          ${rg.enabled ? t('sechub.rg_turn_off', 'Turn off guard') : t('sechub.rg_turn_on', 'Turn on guard')}
        </button>
        <button
          type="button"
          class="sechub-btn"
          data-sh-act="${rg.canaries ? 'rg-canaries-off' : 'rg-canaries-on'}"
          title="${_busy ? busyTip : t('sechub.rg_canaries_tip', 'Toggle honeypot canary files in watched shares')}"
          ${_busy ? raw('disabled') : raw('')}
        >
          ${rg.canaries ? t('sechub.rg_disable_canaries', 'Disable canaries') : t('sechub.rg_enable_canaries', 'Enable canaries')}
        </button>
        <button
          type="button"
          class="sechub-btn"
          data-sh-act="rg-test-alert"
          title="${_busy ? busyTip : t('sechub.rg_test_alert', 'Send test alert')}"
          ${_busy ? raw('disabled') : raw('')}
        >
          ${t('sechub.rg_test_alert', 'Send test alert')}
        </button>
      </div>

      ${
        snapshots.length
          ? html`<details class="sechub-details">
              <summary>
                ${t(
                  'sechub.rg_snapshots_summary',
                  '{count, plural, one {# protected snapshot} other {# protected snapshots}}',
                  { count: snapshots.length }
                )}
              </summary>
              <div class="sechub-details-body">
                <pre class="sechub-code">${snapshots.join('\n')}</pre>
              </div>
            </details>`
          : ''
      }

      <details class="sechub-details">
        <summary>${t('sechub.rg_tune_summary', 'Tune detection thresholds')}</summary>
        <div class="sechub-details-body">
          <form class="sechub-form" id="sechub-rg-thresholds-form">
            <label class="sechub-field sechub-field-sm">
              <span class="sechub-label">${t('sechub.rg_rename_limit', 'Rename/delete threshold')}</span>
              <input
                type="number"
                class="sechub-input sechub-mono"
                name="rename_delete_limit"
                min="3"
                max="100000"
                value="${String(rg.rename_delete_limit || 150)}"
                required
              />
            </label>
            <label class="sechub-field sechub-field-sm">
              <span class="sechub-label">${t('sechub.rg_suspicious_limit', 'Suspicious extension limit')}</span>
              <input
                type="number"
                class="sechub-input sechub-mono"
                name="suspicious_limit"
                min="3"
                max="100000"
                value="${String(rg.suspicious_limit || 10)}"
                required
              />
            </label>
            <button
              type="submit"
              class="sechub-btn is-primary"
              title="${_busy ? busyTip : t('sechub.rg_save_thresholds', 'Save thresholds')}"
              ${_busy ? raw('disabled') : raw('')}
            >
              ${t('sechub.rg_save_thresholds', 'Save thresholds')}
            </button>
          </form>
        </div>
      </details>
    </section>

    <section class="sechub-card" aria-label="${t('sechub.rg_events_title', 'Recent Guard Events')}">
      <div class="sechub-card-head">
        <h3 class="sechub-card-title">${t('sechub.rg_events_title', 'Recent Guard Events')}</h3>
      </div>
      ${eventsHtml}
    </section>
  `;
}

function renderMalwareTab() {
  const mw = _data?.malware?.scanner || {};
  const kinds = mw.kinds || {};
  const quarantine = Array.isArray(mw.quarantine) ? mw.quarantine : [];
  const busyTip = t('sechub.busy_tip', 'Applying change…');
  const qCountText = t('sechub.mw_q_count', '{count, plural, one {# quarantined file} other {# quarantined files}}', {
    count: quarantine.length,
  });

  const statusText = !mw.enabled
    ? t('sechub.state_off', 'Off')
    : mw.ready
      ? t('sechub.mw_ready', 'Scanning')
      : mw.running
        ? t('sechub.mw_starting', 'Updating signatures…')
        : t('sechub.mw_stopped', 'Stopped');

  const statusCls = !mw.enabled ? 'is-muted' : mw.ready ? 'is-ok' : 'is-warn';

  const qHtml = quarantine.length
    ? html`<div class="kb-datatable-wrap">
        <table class="kb-datatable kb-datatable--compact">
          <thead>
            <tr>
              <th>${t('sechub.col_file', 'File')}</th>
              <th>${t('sechub.col_threat', 'Threat')}</th>
              <th>${t('sechub.col_location', 'Location & time')}</th>
              <th class="is-end">${t('sechub.col_actions', 'Actions')}</th>
            </tr>
          </thead>
          <tbody>
            ${quarantine.map((item) => {
              const srcKind =
                item.kind === 'upload_link'
                  ? t('sechub.mw_src_link', 'Upload link')
                  : item.kind === 'inbox'
                    ? t('sechub.mw_src_inbox', 'Inbox')
                    : item.kind === 'upload'
                      ? t('sechub.mw_src_upload', 'Upload')
                      : item.kind || '';
              const srcWho = item.who ? t('sechub.mw_by', 'by {who}', { who: item.who }) : '';
              const srcLine = [srcKind, srcWho].filter(Boolean).join(' · ');
              return html`<tr>
                <td class="is-strong">
                  <div>${item.name || item.id}</div>
                  ${srcLine ? html`<div class="sechub-item-meta">${srcLine}</div>` : ''}
                </td>
                <td>${statusPill('is-crit', item.threat || t('sechub.sev_critical', 'Critical'))}</td>
                <td class="is-muted">${[item.path, fmtWhen(item.at)].filter(Boolean).join(' · ')}</td>
                <td class="is-end">
                  <div class="kb-actions">
                    <button
                      type="button"
                      class="sechub-btn is-small"
                      data-sh-mw-restore="${item.id}"
                      title="${_busy ? busyTip : t('sechub.mw_restore_tip', 'Restore this file from quarantine')}"
                      ${_busy ? raw('disabled') : raw('')}
                    >
                      ${t('sechub.mw_restore', 'Restore')}
                    </button>
                    <button
                      type="button"
                      class="sechub-btn is-small is-danger"
                      data-sh-mw-delete="${item.id}"
                      data-sh-mw-name="${item.name || item.id}"
                      title="${_busy ? busyTip : t('sechub.mw_delete_tip', 'Permanently delete this quarantined file')}"
                      ${_busy ? raw('disabled') : raw('')}
                    >
                      ${t('sechub.mw_delete', 'Delete')}
                    </button>
                  </div>
                </td>
              </tr>`;
            })}
          </tbody>
        </table>
      </div>`
    : html`<p class="sechub-empty">
        ${t('sechub.mw_q_empty', 'No quarantined files. Everything scanned came back clean.')}
      </p>`;

  return html`
    <section class="sechub-card" aria-label="${t('sechub.mw_title', 'ClamAV Malware Scanner')}">
      <div class="sechub-card-head">
        <div class="sechub-card-head-left">
          <h2 class="sechub-card-title">${t('sechub.mw_title', 'ClamAV Malware Scanner')}</h2>
          <p class="sechub-card-sub">
            ${t(
              'sechub.mw_desc',
              'Scans incoming files with ClamAV and isolates flagged threats in quarantine without scanning existing library disks.'
            )}
          </p>
        </div>
        ${statusPill(statusCls, statusText)}
      </div>

      <div class="sechub-kv-grid">
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.mw_signatures', 'Signatures')}</span>
          <span class="sechub-kv-val sechub-mono">${mw.signatures || '—'}</span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.mw_scanned', 'Scanned')}</span>
          <span class="sechub-kv-val sechub-mono">${formatNumber(mw.scanned || 0)}</span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.mw_found', 'Threats found')}</span>
          <span class="sechub-kv-val sechub-mono">${formatNumber(mw.found || 0)}</span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.mw_limit', 'Max file size')}</span>
          <span class="sechub-kv-val sechub-mono">${formatNumber(mw.limit_mb || 25)} MB</span>
        </div>
      </div>

      ${
        mw.enabled
          ? html`<div class="sechub-checks-stack">
              <label class="sechub-check-row">
                <input
                  type="checkbox"
                  data-sh-mw-kind="upload_link"
                  ${kinds.upload_link ? raw('checked') : raw('')}
                  ${_busy ? raw('disabled') : raw('')}
                />
                <span>${t('sechub.mw_kind_link', 'Files sent through upload links')}</span>
              </label>
              <label class="sechub-check-row">
                <input
                  type="checkbox"
                  data-sh-mw-kind="inbox"
                  ${kinds.inbox ? raw('checked') : raw('')}
                  ${_busy ? raw('disabled') : raw('')}
                />
                <span>${t('sechub.mw_kind_inbox', 'Files shared into Inbox from phones')}</span>
              </label>
              <label class="sechub-check-row">
                <input
                  type="checkbox"
                  data-sh-mw-kind="upload"
                  ${kinds.upload ? raw('checked') : raw('')}
                  ${_busy ? raw('disabled') : raw('')}
                />
                <span>${t('sechub.mw_kind_upload', 'All files uploaded through Kiboto')}</span>
              </label>
            </div>`
          : ''
      }

      <div class="sechub-btn-row">
        <button
          type="button"
          class="sechub-btn ${mw.enabled ? 'is-danger' : 'is-primary'}"
          data-sh-act="${mw.enabled ? 'mw-disable' : 'mw-enable'}"
          title="${_busy ? busyTip : t('sechub.mw_toggle_tip', 'Turn ClamAV malware scanner on or off')}"
          ${_busy ? raw('disabled') : raw('')}
        >
          ${mw.enabled ? t('sechub.mw_turn_off', 'Turn off scanner') : t('sechub.mw_turn_on', 'Turn on scanner')}
        </button>
      </div>
    </section>

    <section class="sechub-card" aria-label="${t('sechub.mw_quarantine_title', 'Quarantine')}">
      <div class="sechub-card-head">
        <h3 class="sechub-card-title">${t('sechub.mw_quarantine_title', 'Quarantine')}</h3>
        ${statusPill(quarantine.length ? 'is-crit' : 'is-ok', qCountText)}
      </div>
      ${qHtml}
    </section>
  `;
}

function renderBlocksList(blocks) {
  const busyTip = t('sechub.busy_tip', 'Applying change…');
  const list = Array.isArray(blocks) ? blocks : [];
  const query = _blockSearch.trim().toLowerCase();
  const visible = list.filter((b) => {
    const exp = b.until ?? b.expires_at;
    if (_blockFilter === 'temp' && !exp) return false;
    if (_blockFilter === 'perm' && exp) return false;
    if (query) {
      const hay = `${b.ip || ''} ${b.reason || ''}`.toLowerCase();
      if (!hay.includes(query)) return false;
    }
    return true;
  });
  return visible.length
    ? html`<ul class="sechub-list">
        ${visible.map((b) => {
          const exp = b.until ?? b.expires_at;
          return html`<li class="sechub-list-item">
            <div class="sechub-item-main">
              <span class="sechub-item-title sechub-mono">${b.ip}</span>
              <span class="sechub-item-meta">
                ${[
                  b.reason || '',
                  exp
                    ? t('sechub.expires_at', 'Until {when}', { when: fmtWhen(exp) })
                    : t('sechub.permanent', 'Permanent'),
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
            </div>
            <button
              type="button"
              class="sechub-btn is-small"
              data-sh-unblock="${b.ip}"
              title="${_busy ? busyTip : t('sechub.unblock_tip', 'Remove this IP block')}"
              ${_busy ? raw('disabled') : raw('')}
            >
              ${t('sechub.unblock', 'Unblock')}
            </button>
          </li>`;
        })}
      </ul>`
    : html`<p class="sechub-empty">${t('sechub.no_blocks', 'No IP addresses are currently blocked.')}</p>`;
}

function renderExposureMapCard(expMap) {
  const map = expMap && typeof expMap === 'object' ? expMap : null;
  const zones = map?.zones || { internet: [], tailnet: [], lan: [] };
  const internet = Array.isArray(zones.internet) ? zones.internet : [];
  const tailnet = Array.isArray(zones.tailnet) ? zones.tailnet : [];
  const lan = Array.isArray(zones.lan) ? zones.lan : [];
  const vpnActive = Boolean(map?.vpn_active);

  const renderZoneItem = (item) => {
    const canManage = Boolean(item.can_manage_access);
    const target = String(item.action_target || '');
    const appName = canManage ? String(item.name || '') : '';
    const detail = String(item.detail || '');
    const meta = item.sign_in_only ? t('sechub.exp_signin_guard', 'Kiboto sign-in') : detail;
    const inner = html`<span class="sechub-exp-item-name">${item.name || '—'}</span>
      ${meta ? html`<span class="sechub-exp-item-meta">${meta}</span>` : ''}`;
    if (canManage && appName) {
      return html`<li>
        <button
          type="button"
          class="sechub-exp-item is-clickable"
          data-sh-app-access="${appName}"
          title="${t('sechub.exp_manage_app_tip', 'Open access controls for {name}', { name: appName })}"
        >
          ${inner}
        </button>
      </li>`;
    }
    if (target.startsWith('settings:') || target.startsWith('tab:')) {
      return html`<li>
        <button
          type="button"
          class="sechub-exp-item is-clickable"
          data-sh-exp-target="${target}"
          title="${t('sechub.exp_open_setting_tip', 'Open settings for {name}', { name: item.name || '' })}"
        >
          ${inner}
        </button>
      </li>`;
    }
    return html`<li><div class="sechub-exp-item">${inner}</div></li>`;
  };

  const cols = [
    {
      key: 'internet',
      title: t('sechub.zone_internet', 'Internet'),
      desc: t('sechub.zone_internet_desc', 'Reachable publicly via Tunnel, HTTPS, or Funnel'),
      tone: internet.length > 0 ? 'is-warn' : 'is-ok',
      empty: t('sechub.zone_internet_empty', 'Nothing exposed to the public internet.'),
      items: internet,
    },
    {
      key: 'tailnet',
      title: t('sechub.zone_tailnet', 'Tailnet / VPN'),
      desc: vpnActive
        ? t('sechub.zone_tailnet_desc', 'Reachable only by paired VPN devices')
        : t('sechub.zone_tailnet_off', 'Private VPN is currently off'),
      tone: vpnActive ? 'is-accent' : 'is-muted',
      empty: vpnActive
        ? t('sechub.zone_tailnet_empty', 'No apps set to VPN-only.')
        : t('sechub.zone_tailnet_off_empty', 'Turn on Tailscale or NetBird for private remote access.'),
      items: tailnet,
    },
    {
      key: 'lan',
      title: t('sechub.zone_lan', 'Home LAN only'),
      desc: t('sechub.zone_lan_desc', 'Reachable on your local home network only'),
      tone: 'is-ok',
      empty: t('sechub.zone_lan_empty', 'No local-only services reported.'),
      items: lan,
    },
  ];

  return html`<section class="sechub-card sechub-exposure-card" aria-label="${t('sechub.exposure_map_title', 'Who can reach what?')}">
    <div class="sechub-card-head">
      <div>
        <h2 class="sechub-card-title">${t('sechub.exposure_map_title', 'Who can reach what?')}</h2>
        <p class="sechub-card-sub">${t('sechub.exposure_map_sub', 'Apps and services grouped by network reachability — click any app to adjust its access.')}</p>
      </div>
    </div>
    <div class="sechub-exposure-grid">
      ${cols.map(
        (col) => html`<div class="sechub-exp-zone is-zone-${col.key}">
          <div class="sechub-exp-zone-head">
            <span class="sechub-exp-zone-title">${col.title}</span>
            ${statusPill(col.tone, String(col.items.length))}
          </div>
          <p class="sechub-exp-zone-desc">${col.desc}</p>
          ${
            col.items.length
              ? html`<ul class="sechub-exp-list">${col.items.map(renderZoneItem)}</ul>`
              : html`<p class="sechub-empty">${col.empty}</p>`
          }
        </div>`
      )}
    </div>
  </section>`;
}

function renderNetworkTab() {
  const net = _data?.network || {};
  const fw = net.firewall || {};
  const blocks = Array.isArray(net.ip_blocks) ? net.ip_blocks : [];
  const ipPolicy = net.ip_block_policy || {
    auto_block_enabled: true,
    fail_limit: 20,
    fail_window_minutes: 15,
    block_hours: 1,
  };
  const allowlist = Array.isArray(net.ip_allowlist) ? net.ip_allowlist : [];
  const callerIp = String(net.caller_ip || '');
  const sessions = Array.isArray(net.active_sessions) ? net.active_sessions : [];
  const portsInfo = net.listening_ports || {};
  const allPorts = Array.isArray(portsInfo.ports) ? portsInfo.ports : [];
  const visiblePorts = _portFilter === 'exposed' ? allPorts.filter((p) => p.exposure === 'all_interfaces') : allPorts;
  const failed = Array.isArray(net.failed_signins) ? net.failed_signins : [];
  const blockedSet = new Set(blocks.map((b) => String(b.ip || '')));
  const busyTip = t('sechub.busy_tip', 'Applying change…');

  const allowSet = new Set(allowlist.map((a) => String(a.cidr || '').split('/')[0]));
  const canAllowMyIp = Boolean(callerIp) && !allowSet.has(callerIp);
  const allowMyIpDisabled = _busy || !canAllowMyIp;
  const allowMyIpTitle = _busy
    ? busyTip
    : canAllowMyIp
      ? t('sechub.allow_my_ip', 'Allow my IP')
      : t('sechub.allow_my_ip_na', 'Current IP unavailable or already allowed');

  const me = currentUser();
  const myUsername = String(me?.username || '');
  const myUserId = String(me?.id || me?.user_id || '');
  const myOtherSessions = sessions.filter(
    (s) => !s.is_current && ((myUserId && s.user_id === myUserId) || (myUsername && s.username === myUsername))
  );
  const revokeOthersDisabled = _busy || myOtherSessions.length === 0;
  const revokeOthersTitle = _busy
    ? busyTip
    : myOtherSessions.length === 0
      ? t('sechub.sessions_no_others', 'No other active sessions')
      : t('sechub.sessions_revoke_others', 'Sign out my other sessions');

  const fwUnavailableMsg = firewallWhyNot(fw.why_not);
  const fwToggleDisabled = _busy || !fw.possible;
  const fwToggleTitle = !fw.possible
    ? fwUnavailableMsg
    : _busy
      ? busyTip
      : t('sechub.fw_toggle_tip', 'Turn the host firewall on or off');

  const portsCountText = t('sechub.ports_total', '{count, plural, one {# listening port} other {# listening ports}}', {
    count: Number(portsInfo.total_count || allPorts.length),
  });
  const exposedCountText = t('sechub.ports_exposed', '{count, plural, one {# exposed} other {# exposed}}', {
    count: Number(portsInfo.exposed_count || 0),
  });
  const blocksCountText = t('sechub.blocks_count', '{count, plural, one {# blocked IP} other {# blocked IPs}}', {
    count: blocks.length,
  });

  const allowlistHtml = allowlist.length
    ? html`<ul class="sechub-list">
        ${allowlist.map((entry) => {
          const rmDisabled = _busy || Boolean(entry.readonly);
          const rmTitle = entry.readonly
            ? t('sechub.allowlist_env_tip', 'Set via KIBOTO_TRUSTED_IPS')
            : _busy
              ? busyTip
              : t('sechub.allowlist_remove', 'Remove');
          return html`<li class="sechub-list-item">
            <div class="sechub-item-main">
              <span class="sechub-item-title sechub-mono">${entry.cidr}</span>
              ${entry.note ? html`<span class="sechub-item-meta">${entry.note}</span>` : ''}
            </div>
            <div class="kb-actions">
              ${entry.readonly ? statusPill('is-muted', t('sechub.allowlist_env', 'Env')) : ''}
              <button
                type="button"
                class="sechub-btn is-small"
                data-sh-allowlist-remove="${entry.cidr}"
                title="${rmTitle}"
                ${rmDisabled ? raw('disabled') : raw('')}
              >
                ${t('sechub.allowlist_remove', 'Remove')}
              </button>
            </div>
          </li>`;
        })}
      </ul>`
    : html`<p class="sechub-empty">${t('sechub.allowlist_empty', 'No allowlisted IPs.')}</p>`;

  const blocksHtml = renderBlocksList(blocks);

  const sessionsHtml = sessions.length
    ? html`<div class="kb-datatable-wrap">
        <table class="kb-datatable kb-datatable--compact">
          <thead>
            <tr>
              <th>${t('sechub.col_user', 'User')}</th>
              <th>${t('sechub.col_device', 'Device')}</th>
              <th>${t('sechub.col_address', 'Address')}</th>
              <th>${t('sechub.col_last_active', 'Last active')}</th>
              <th class="is-end">${t('sechub.col_actions', 'Actions')}</th>
            </tr>
          </thead>
          <tbody>
            ${sessions.map((s) => {
              const isOtherUser =
                Boolean(s.username) &&
                (!myUsername || s.username !== myUsername) &&
                (!myUserId || s.user_id !== myUserId);
              return html`<tr>
                <td class="is-strong">${s.username || '—'}</td>
                <td>${s.device || '—'}</td>
                <td class="is-mono">${s.ip_address || '—'}</td>
                <td class="is-muted">${fmtWhen(s.last_active_at)}</td>
                <td class="is-end">
                  ${
                    s.is_current
                      ? statusPill('is-ok', t('sechub.session_this', 'This device'))
                      : s.can_revoke
                        ? html`<button
                            type="button"
                            class="sechub-btn is-small is-danger"
                            data-sh-revoke-session="${s.id}"
                            data-sh-revoke-user="${s.username || ''}"
                            data-sh-revoke-device="${s.device || s.ip_address || s.id}"
                            data-sh-revoke-other="${isOtherUser ? '1' : '0'}"
                            title="${_busy ? busyTip : t('sechub.session_signout', 'Sign out')}"
                            ${_busy ? raw('disabled') : raw('')}
                          >
                            ${t('sechub.session_signout', 'Sign out')}
                          </button>`
                        : statusPill('is-muted', t('sechub.session_protected', 'Protected'))
                  }
                </td>
              </tr>`;
            })}
          </tbody>
        </table>
      </div>`
    : html`<p class="sechub-empty">${t('sechub.sessions_empty', 'No active sessions.')}</p>`;

  const portsHtml = !portsInfo.supported
    ? html`<p class="sechub-empty">
        ${t('sechub.ports_unsupported', 'Listening port inspection is unavailable on this host.')}
      </p>`
    : visiblePorts.length
      ? html`<div class="kb-datatable-wrap">
          <table class="kb-datatable kb-datatable--compact sechub-table">
            <thead>
              <tr>
                <th>${t('sechub.col_proto', 'Proto')}</th>
                <th>${t('sechub.col_address', 'Address')}</th>
                <th>${t('sechub.col_port', 'Port')}</th>
                <th>${t('sechub.col_process', 'Process')}</th>
                <th>${t('sechub.col_pid', 'PID')}</th>
                <th>${t('sechub.col_exposure', 'Exposure')}</th>
              </tr>
            </thead>
            <tbody>
              ${visiblePorts.map(
                (p) => html`<tr>
                  <td class="is-mono">${String(p.protocol || '').toUpperCase()}</td>
                  <td class="is-mono">${p.address || '*'}</td>
                  <td class="is-mono is-strong">${formatNumber(p.port || 0)}</td>
                  <td>${p.process || '—'}</td>
                  <td class="is-mono is-muted">${p.pid ? formatNumber(p.pid) : '—'}</td>
                  <td>
                    ${statusPill(
                      p.exposure === 'all_interfaces' ? 'is-warn' : 'is-muted',
                      p.exposure === 'all_interfaces'
                        ? t('sechub.exp_all', 'All interfaces')
                        : p.exposure === 'loopback'
                          ? t('sechub.exp_loopback', 'Loopback')
                          : t('sechub.exp_specific', 'Specific IP')
                    )}
                  </td>
                </tr>`
              )}
            </tbody>
          </table>
        </div>`
      : html`<p class="sechub-empty">${t('sechub.ports_empty', 'No matching listening ports.')}</p>`;

  const failedHtml = failed.length
    ? html`<ul class="sechub-list">
        ${failed.map(
          (ev) => html`<li class="sechub-list-item">
            <div class="sechub-item-main">
              <span class="sechub-item-title">${ev.label || ev.event_type}</span>
              <span class="sechub-item-meta">
                ${[ev.actor_username || t('sechub.unknown_user', 'Unknown user'), ev.actor_ip, fmtWhen(ev.timestamp)]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
            </div>
            ${
              ev.actor_ip && !blockedSet.has(ev.actor_ip)
                ? html`<button
                    type="button"
                    class="sechub-btn is-small is-danger"
                    data-sh-quick-block="${ev.actor_ip}"
                    title="${_busy ? busyTip : t('sechub.quick_block_tip', 'Block this IP address for 24 hours')}"
                    ${_busy ? raw('disabled') : raw('')}
                  >
                    ${t('sechub.block_ip', 'Block IP')}
                  </button>`
                : statusPill('is-muted', ev.status || 'failed')
            }
          </li>`
        )}
      </ul>`
    : html`<p class="sechub-empty">${t('sechub.no_failed_signins', 'No recent failed sign-in attempts.')}</p>`;

  return html`
    ${renderExposureMapCard(net.exposure_map)}
    <section class="sechub-card" aria-label="${t('sechub.fw_title', 'Host Firewall')}">
      <div class="sechub-card-head">
        <div class="sechub-card-head-left">
          <h2 class="sechub-card-title">${t('sechub.fw_title', 'Host Firewall')}</h2>
          <p class="sechub-card-sub">
            ${
              fw.possible
                ? t('sechub.fw_desc', 'Allows your home network while restricting outside access to selected services.')
                : fwUnavailableMsg
            }
          </p>
        </div>
        ${statusPill(fw.enabled ? 'is-ok' : 'is-muted', fw.enabled ? t('sechub.state_on', 'On') : t('sechub.state_off', 'Off'))}
      </div>

      ${
        fw.trial
          ? html`<div class="sechub-banner">
              <div>
                <p class="sechub-banner-title">${t('sechub.fw_trial_title', 'Firewall trial active')}</p>
                <p class="sechub-banner-desc">
                  ${t('sechub.fw_trial_desc', 'Confirm you can still reach Kiboto, or it will automatically revert.')}
                </p>
              </div>
              <div class="sechub-btn-row">
                <button
                  type="button"
                  class="sechub-btn is-primary"
                  data-sh-act="fw-keep"
                  title="${_busy ? busyTip : t('sechub.fw_keep_tip', 'Confirm and keep the firewall enabled')}"
                  ${_busy ? raw('disabled') : raw('')}
                >
                  ${t('sechub.fw_keep', 'Keep firewall on')}
                </button>
                <button
                  type="button"
                  class="sechub-btn"
                  data-sh-act="fw-back"
                  title="${_busy ? busyTip : t('sechub.fw_back_tip', 'Revert the firewall trial now')}"
                  ${_busy ? raw('disabled') : raw('')}
                >
                  ${t('sechub.fw_back', 'Turn back off')}
                </button>
              </div>
            </div>`
          : ''
      }

      <div class="sechub-kv-grid">
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.fw_home_nets', 'Home networks')}</span>
          <span class="sechub-kv-val sechub-mono">${(fw.home || []).join(', ') || '—'}</span>
        </div>
      </div>

      <div class="sechub-btn-row">
        <button
          type="button"
          class="sechub-btn ${fw.enabled ? 'is-danger' : 'is-primary'}"
          data-sh-act="${fw.enabled ? 'fw-disable' : 'fw-enable'}"
          title="${fwToggleTitle}"
          ${fwToggleDisabled ? raw('disabled') : raw('')}
        >
          ${fw.enabled ? t('sechub.fw_turn_off', 'Turn off firewall') : t('sechub.fw_turn_on', 'Turn on firewall')}
        </button>
      </div>

      ${
        fw.rules
          ? html`<details class="sechub-details">
              <summary>${t('sechub.fw_rules_summary', 'View firewall rules (nftables)')}</summary>
              <div class="sechub-details-body">
                <pre class="sechub-code">${fw.rules}</pre>
              </div>
            </details>`
          : ''
      }
    </section>

    <section class="sechub-card" aria-label="${t('sechub.policy_title', 'Auto-Block & Allowlist')}">
      <div class="sechub-card-head">
        <h3 class="sechub-card-title">${t('sechub.policy_title', 'Auto-Block & Allowlist')}</h3>
        ${statusPill(
          ipPolicy.auto_block_enabled ? 'is-ok' : 'is-muted',
          ipPolicy.auto_block_enabled ? t('sechub.state_on', 'On') : t('sechub.state_off', 'Off')
        )}
      </div>

      <form class="sechub-form" id="sechub-ip-policy-form">
        <label class="sechub-check-row">
          <input
            type="checkbox"
            name="auto_block_enabled"
            ${ipPolicy.auto_block_enabled ? raw('checked') : raw('')}
          />
          <span>${t('sechub.policy_enable', 'Auto-block failed sign-ins')}</span>
        </label>
        <label class="sechub-field sechub-field-sm">
          <span class="sechub-label">${t('sechub.policy_fail_limit', 'Failed attempts')}</span>
          <input
            type="number"
            class="sechub-input sechub-mono"
            name="fail_limit"
            min="3"
            max="100"
            value="${String(ipPolicy.fail_limit ?? 20)}"
            required
          />
        </label>
        <label class="sechub-field sechub-field-sm">
          <span class="sechub-label">${t('sechub.policy_window', 'Window (min)')}</span>
          <input
            type="number"
            class="sechub-input sechub-mono"
            name="fail_window_minutes"
            min="1"
            max="1440"
            value="${String(ipPolicy.fail_window_minutes ?? 15)}"
            required
          />
        </label>
        <label class="sechub-field sechub-field-sm">
          <span class="sechub-label">${t('sechub.policy_hours', 'Block (hours)')}</span>
          <input
            type="number"
            class="sechub-input sechub-mono"
            name="block_hours"
            min="0.25"
            max="8760"
            step="0.25"
            value="${String(ipPolicy.block_hours ?? 1)}"
            required
          />
        </label>
        <button
          type="submit"
          class="sechub-btn is-primary"
          title="${_busy ? busyTip : t('sechub.policy_save', 'Save policy')}"
          ${_busy ? raw('disabled') : raw('')}
        >
          ${t('sechub.policy_save', 'Save policy')}
        </button>
      </form>

      <hr class="sechub-divider" />
      <h4 class="sechub-subhead">${t('sechub.allowlist_title', 'IP Allowlist')}</h4>

      <form class="sechub-form" id="sechub-allowlist-form">
        <label class="sechub-field">
          <span class="sechub-label">${t('sechub.allowlist_cidr', 'IP or CIDR')}</span>
          <input
            type="text"
            class="sechub-input sechub-mono"
            name="cidr"
            value="${_allowCidr}"
            placeholder="192.168.1.0/24"
            data-sample="1"
            autocomplete="off"
            required
          />
        </label>
        <label class="sechub-field">
          <span class="sechub-label">${t('sechub.allowlist_note', 'Note')}</span>
          <input
            type="text"
            class="sechub-input"
            name="note"
            value="${_allowNote}"
            placeholder="${t('sechub.allowlist_note', 'Note')}"
            autocomplete="off"
          />
        </label>
        <button
          type="submit"
          class="sechub-btn"
          title="${_busy ? busyTip : t('sechub.allowlist_add', 'Allow IP')}"
          ${_busy ? raw('disabled') : raw('')}
        >
          ${t('sechub.allowlist_add', 'Allow IP')}
        </button>
        <button
          type="button"
          class="sechub-btn"
          data-sh-allow-my-ip="${callerIp}"
          title="${allowMyIpTitle}"
          ${allowMyIpDisabled ? raw('disabled') : raw('')}
        >
          ${t('sechub.allow_my_ip', 'Allow my IP')}
        </button>
      </form>
      ${allowlistHtml}
    </section>

    <section class="sechub-card" aria-label="${t('sechub.blocks_title', 'Blocked IP Addresses')}">
      <div class="sechub-card-head">
        <h3 class="sechub-card-title">${t('sechub.blocks_title', 'Blocked IP Addresses')}</h3>
        ${statusPill(blocks.length ? 'is-warn' : 'is-ok', blocksCountText)}
      </div>
      <form class="sechub-form" id="sechub-block-form">
        <label class="sechub-field">
          <span class="sechub-label">${t('sechub.block_ip_label', 'IP address')}</span>
          <input
            type="text"
            class="sechub-input sechub-mono"
            name="ip"
            value="${_blockIp}"
            placeholder="203.0.113.10"
            data-sample="1"
            autocomplete="off"
            required
          />
        </label>
        <label class="sechub-field">
          <span class="sechub-label">${t('sechub.block_reason_label', 'Reason')}</span>
          <input
            type="text"
            class="sechub-input"
            name="reason"
            value="${_blockReason}"
            placeholder="${t('sechub.block_reason_ph', 'Blocked by admin')}"
            autocomplete="off"
          />
        </label>
        <label class="sechub-field sechub-field-sm">
          <span class="sechub-label">${t('sechub.block_duration_label', 'Duration')}</span>
          <select class="sechub-select" name="hours">
            <option value="1" ${_blockHours === '1' ? raw('selected') : raw('')}>${t('sechub.dur_1h', '1 hour')}</option>
            <option value="24" ${_blockHours === '24' ? raw('selected') : raw('')}>
              ${t('sechub.dur_24h', '24 hours')}
            </option>
            <option value="168" ${_blockHours === '168' ? raw('selected') : raw('')}>
              ${t('sechub.dur_7d', '7 days')}
            </option>
            <option value="" ${_blockHours === '' ? raw('selected') : raw('')}>
              ${t('sechub.permanent', 'Permanent')}
            </option>
          </select>
        </label>
        <button
          type="submit"
          class="sechub-btn is-danger"
          title="${_busy ? busyTip : t('sechub.block_submit_tip', 'Add this IP to the block list')}"
          ${_busy ? raw('disabled') : raw('')}
        >
          ${t('sechub.block_ip', 'Block IP')}
        </button>
      </form>
      <div class="sechub-toolbar-row">
        <input
          type="search"
          id="sechub-block-search"
          class="sechub-input sechub-search-input"
          value="${_blockSearch}"
          placeholder="${t('sechub.blocks_search_ph', 'Filter IP or reason…')}"
          aria-label="${t('sechub.blocks_search_ph', 'Filter IP or reason…')}"
        />
        <div class="sechub-seg-group" role="group" aria-label="${t('sechub.blocks_title', 'Blocked IP Addresses')}">
          <button
            type="button"
            class="sechub-seg ${_blockFilter === 'all' ? 'is-active' : ''}"
            data-sh-block-filter="all"
            aria-pressed="${_blockFilter === 'all' ? 'true' : 'false'}"
          >
            ${t('sechub.filter_all', 'All')}
          </button>
          <button
            type="button"
            class="sechub-seg ${_blockFilter === 'temp' ? 'is-active' : ''}"
            data-sh-block-filter="temp"
            aria-pressed="${_blockFilter === 'temp' ? 'true' : 'false'}"
          >
            ${t('sechub.filter_temp', 'Temporary')}
          </button>
          <button
            type="button"
            class="sechub-seg ${_blockFilter === 'perm' ? 'is-active' : ''}"
            data-sh-block-filter="perm"
            aria-pressed="${_blockFilter === 'perm' ? 'true' : 'false'}"
          >
            ${t('sechub.permanent', 'Permanent')}
          </button>
        </div>
      </div>
      <div id="sechub-blocks-list">${blocksHtml}</div>
    </section>

    <section class="sechub-card" aria-label="${t('sechub.sessions_title', 'Active Sessions')}">
      <div class="sechub-card-head">
        <div class="sechub-card-title-row">
          <h3 class="sechub-card-title">${t('sechub.sessions_title', 'Active Sessions')}</h3>
          <span class="sechub-count-chip">${formatNumber(sessions.length)}</span>
        </div>
        <button
          type="button"
          class="sechub-btn is-small is-danger"
          data-sh-act="revoke-other-sessions"
          title="${revokeOthersTitle}"
          ${revokeOthersDisabled ? raw('disabled') : raw('')}
        >
          ${t('sechub.sessions_revoke_others', 'Sign out my other sessions')}
        </button>
      </div>
      ${sessionsHtml}
    </section>

    <section class="sechub-card" aria-label="${t('sechub.ports_title', 'Listening Ports')}">
      <div class="sechub-card-head">
        <div class="sechub-card-title-row">
          <h3 class="sechub-card-title">${t('sechub.ports_title', 'Listening Ports')}</h3>
          <span class="sechub-count-chip">${portsCountText}</span>
          ${statusPill(portsInfo.exposed_count ? 'is-warn' : 'is-ok', exposedCountText)}
        </div>
        <div class="sechub-seg-group">
          <button
            type="button"
            class="sechub-seg ${_portFilter === 'all' ? 'is-active' : ''}"
            data-sh-port-filter="all"
            aria-pressed="${_portFilter === 'all' ? 'true' : 'false'}"
          >
            ${t('sechub.filter_all', 'All')}
          </button>
          <button
            type="button"
            class="sechub-seg ${_portFilter === 'exposed' ? 'is-active' : ''}"
            data-sh-port-filter="exposed"
            aria-pressed="${_portFilter === 'exposed' ? 'true' : 'false'}"
          >
            ${t('sechub.filter_exposed', 'Exposed only')}
          </button>
        </div>
      </div>
      ${portsHtml}
    </section>

    <section class="sechub-card" aria-label="${t('sechub.failed_signins_title', 'Recent Failed Sign-ins')}">
      <div class="sechub-card-head">
        <h3 class="sechub-card-title">${t('sechub.failed_signins_title', 'Recent Failed Sign-ins')}</h3>
      </div>
      ${failedHtml}
    </section>
  `;
}

function renderHardwareTab() {
  const hwWrap = _data?.hardware || {};
  const host = hwWrap.host || {};
  const sbStatus = hwWrap.secure_boot_status || 'off';
  const ascan = hwWrap.app_scan || {};
  const apps = Array.isArray(ascan.apps) ? ascan.apps : [];
  const serious = apps.filter((a) => a.serious);
  const exposedAi = Array.isArray(hwWrap.exposed_ai_runtimes) ? hwWrap.exposed_ai_runtimes : [];
  const flags = Array.isArray(host.crypto_flags) ? host.crypto_flags : [];
  const tpmDevices = Array.isArray(host.tpm_devices) ? host.tpm_devices : [];
  const busyTip = t('sechub.busy_tip', 'Applying change…');

  const scanNowDisabled = _busy || !ascan.on || Boolean(ascan.job);
  const scanNowTitle = !ascan.on
    ? t('sechub.ascan_off_tip', 'Turn on container vulnerability scanning first')
    : ascan.job
      ? t('sechub.ascan_running_tip', 'A vulnerability scan is already running')
      : _busy
        ? busyTip
        : t('sechub.ascan_now_tip', 'Run a container vulnerability scan now');

  const turnOnScanDisabled = _busy || !ascan.pinned;
  const turnOnScanTitle = !ascan.pinned
    ? t('sechub.ascan_unpinned_tip', 'No verified Trivy image is configured for this version')
    : _busy
      ? busyTip
      : t('sechub.ascan_on_tip', 'Enable daily container vulnerability scanning');

  const seriousSummary = serious.length
    ? t(
        'sechub.ascan_serious_count',
        '{count, plural, one {# app has fixable serious findings} other {# apps have fixable serious findings}}',
        { count: serious.length }
      )
    : t('sechub.ascan_none', 'No apps have fixable serious vulnerabilities.');

  const sbLabel =
    sbStatus === 'waiting'
      ? t('sechub.sb_waiting', 'Waiting for MOK enrollment')
      : sbStatus === 'on' || host.secure_boot === 'enabled'
        ? t('sechub.state_enabled', 'Enabled')
        : host.secure_boot === 'legacy_bios'
          ? t('sechub.sb_legacy', 'Legacy BIOS')
          : t('sechub.state_disabled', 'Disabled');

  const hasExpertHw = flags.length > 0 || tpmDevices.length > 0 || Boolean(host.hw_rng);

  return html`
    <section class="sechub-card" aria-label="${t('sechub.hw_title', 'Hardware Security & Cryptography')}">
      <div class="sechub-card-head">
        <h2 class="sechub-card-title">${t('sechub.hw_title', 'Hardware Security & Cryptography')}</h2>
        ${statusPill(
          sbStatus === 'waiting' ? 'is-warn' : host.tpm_present ? 'is-ok' : 'is-muted',
          sbStatus === 'waiting'
            ? t('sechub.hw_trust_pending', 'Pending')
            : host.tpm_present
              ? t('sechub.posture_ok', 'Protected')
              : t('sechub.hw_trust_standard', 'Standard')
        )}
      </div>

      ${
        sbStatus === 'waiting'
          ? html`<div class="sechub-banner">
              <div>
                <p class="sechub-banner-title">${t('sechub.sb_waiting_title', 'Secure Boot key enrollment pending')}</p>
                <p class="sechub-banner-desc">
                  ${t(
                    'sechub.sb_waiting_desc',
                    'Restart the machine and enroll the queued MOK key on the console screen so signed storage modules load.'
                  )}
                </p>
              </div>
            </div>`
          : ''
      }

      <div class="sechub-kv-grid">
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.hw_tpm', 'TPM 2.0')}</span>
          <span class="sechub-kv-val">
            ${
              host.tpm_present
                ? `${t('sechub.hw_present', 'Present')}${host.tpm_version ? ` (${host.tpm_version})` : ''}`
                : t('sechub.hw_not_detected', 'Not detected')
            }
          </span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.hw_secure_boot', 'Secure Boot')}</span>
          <span class="sechub-kv-val">${sbLabel}</span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.hw_aes', 'AES-NI offload')}</span>
          <span class="sechub-kv-val">
            ${host.aes_ni ? t('sechub.state_enabled', 'Enabled') : t('sechub.hw_not_detected', 'Not detected')}
          </span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.hw_entropy', 'Kernel entropy')}</span>
          <span class="sechub-kv-val sechub-mono">
            ${formatNumber(host.entropy_bits || 0)} / ${formatNumber(host.entropy_pool_bits || 0)} bits
          </span>
        </div>
      </div>

      ${
        hasExpertHw
          ? html`<details class="sechub-details">
              <summary>${t('sechub.hw_details_summary', 'Hardware details & CPU crypto flags')}</summary>
              <div class="sechub-details-body">
                ${
                  tpmDevices.length || host.hw_rng
                    ? html`<div class="sechub-kv-grid">
                        ${
                          tpmDevices.length
                            ? html`<div class="sechub-kv">
                                <span class="sechub-kv-label">${t('sechub.hw_tpm_devices', 'TPM devices')}</span>
                                <span class="sechub-kv-val sechub-mono">${tpmDevices.join(', ')}</span>
                              </div>`
                            : ''
                        }
                        ${
                          host.hw_rng
                            ? html`<div class="sechub-kv">
                                <span class="sechub-kv-label">${t('sechub.hw_rng_label', 'Hardware RNG')}</span>
                                <span class="sechub-kv-val sechub-mono">${host.hw_rng}</span>
                              </div>`
                            : ''
                        }
                      </div>`
                    : ''
                }
                ${
                  flags.length
                    ? html`<div class="sechub-flags" aria-label="${t('sechub.hw_crypto_flags', 'CPU crypto flags')}">
                        ${flags.map((f) => html`<span class="kb-tag kb-tag--ok sechub-mono">${f}</span>`)}
                      </div>`
                    : ''
                }
              </div>
            </details>`
          : ''
      }
    </section>

    <section class="sechub-card" aria-label="${t('sechub.ascan_title', 'Container Vulnerability Scanner')}">
      <div class="sechub-card-head">
        <div class="sechub-card-head-left">
          <h3 class="sechub-card-title">${t('sechub.ascan_title', 'Container Vulnerability Scanner')}</h3>
          <p class="sechub-card-sub">${seriousSummary}</p>
        </div>
        ${statusPill(
          ascan.on ? (serious.length ? 'is-warn' : 'is-ok') : 'is-muted',
          ascan.job
            ? t('sechub.ascan_scanning', 'Scanning…')
            : ascan.on
              ? t('sechub.state_on', 'On')
              : t('sechub.state_off', 'Off')
        )}
      </div>

      ${ascan.last_error ? html`<div class="sechub-error">${ascan.last_error_id ? t(ascan.last_error_id, ascan.last_error, ascan.last_error_params) : ascan.last_error}</div>` : ''}

      <div class="sechub-kv-grid">
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.ascan_db_updated', 'Database updated')}</span>
          <span class="sechub-kv-val">${fmtWhen(ascan.db_updated_at)}</span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.ascan_apps_tracked', 'Apps checked')}</span>
          <span class="sechub-kv-val sechub-mono">${formatNumber(apps.length)}</span>
        </div>
      </div>

      <div class="sechub-btn-row">
        ${
          ascan.on
            ? html`<button
                  type="button"
                  class="sechub-btn is-primary"
                  data-sh-act="ascan-now"
                  title="${scanNowTitle}"
                  ${scanNowDisabled ? raw('disabled') : raw('')}
                >
                  ${t('sechub.ascan_now', 'Scan now')}
                </button>
                <button
                  type="button"
                  class="sechub-btn is-danger"
                  data-sh-act="ascan-off"
                  title="${_busy ? busyTip : t('sechub.ascan_off_btn_tip', 'Turn off container vulnerability scanning')}"
                  ${_busy ? raw('disabled') : raw('')}
                >
                  ${t('sechub.ascan_turn_off', 'Turn off scan')}
                </button>`
            : html`<button
                type="button"
                class="sechub-btn is-primary"
                data-sh-act="ascan-on"
                title="${turnOnScanTitle}"
                ${turnOnScanDisabled ? raw('disabled') : raw('')}
              >
                ${t('sechub.ascan_turn_on', 'Turn on scan')}
              </button>`
        }
      </div>

      ${
        serious.length
          ? html`<div class="kb-datatable-wrap">
              <table class="kb-datatable kb-datatable--compact">
                <thead>
                  <tr>
                    <th>${t('sechub.col_app', 'App')}</th>
                    <th>${t('sechub.col_findings', 'Findings')}</th>
                    <th class="is-end">${t('sechub.col_status', 'Status')}</th>
                  </tr>
                </thead>
                <tbody>
                  ${serious.map(
                    (a) => html`<tr>
                      <td class="is-strong">${a.name}</td>
                      <td>
                        ${t(
                          'sechub.ascan_app_detail',
                          '{count, plural, one {# fixable serious finding} other {# fixable serious findings}}',
                          { count: Number(a.serious || 0) }
                        )}
                      </td>
                      <td class="is-end">
                        ${statusPill(
                          a.kev ? 'is-crit' : 'is-warn',
                          a.kev ? t('sechub.ascan_kev', 'Known exploited') : t('sechub.ascan_fixable', 'Fix available')
                        )}
                      </td>
                    </tr>`
                  )}
                </tbody>
              </table>
            </div>`
          : ''
      }
    </section>

    ${ascan.on ? html`<div id="sechub-fixes-root"></div>` : ''}

    <section class="sechub-card" aria-label="${t('sechub.ai_exposure_title', 'AI Runtime Exposure')}">
      <div class="sechub-card-head">
        <h3 class="sechub-card-title">${t('sechub.ai_exposure_title', 'AI Runtime Exposure')}</h3>
        ${statusPill(
          exposedAi.length ? 'is-warn' : 'is-ok',
          exposedAi.length
            ? t('sechub.ai_exposed_count', '{count, plural, one {# exposed} other {# exposed}}', {
                count: exposedAi.length,
              })
            : t('sechub.state_ok', 'OK')
        )}
      </div>
      ${
        exposedAi.length
          ? html`<ul class="sechub-list">
              ${exposedAi.map(
                (item) => html`<li class="sechub-list-item">
                  <span class="sechub-item-title sechub-mono">${item}</span>
                  ${statusPill('is-warn', t('sechub.exp_all', 'All interfaces'))}
                </li>`
              )}
            </ul>`
          : html`<p class="sechub-empty">
              ${t('sechub.ai_none_exposed', 'No AI runtime containers are published on all interfaces.')}
            </p>`
      }
    </section>
  `;
}

function secCssEscape(value) {
  return String(value).replace(/["\\]/g, '\\$&');
}

function captureSecFocus(root) {
  const active = document.activeElement;
  if (!(active instanceof HTMLElement) || !root.contains(active)) return null;
  const sel =
    active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement
      ? [active.selectionStart, active.selectionEnd]
      : null;
  if (active.id) {
    return { selector: `#${secCssEscape(active.id)}`, sel };
  }
  const form = active.closest('form[id]');
  const name = active.getAttribute('name');
  if (form && name) {
    return { selector: `#${secCssEscape(form.id)} [name="${secCssEscape(name)}"]`, sel };
  }
  for (const attr of [
    'data-sh-act',
    'data-sh-block-filter',
    'data-sh-port-filter',
    'data-sh-action-url',
    'data-sh-revoke-session',
    'data-sh-unblock',
    'data-sh-remove-allow',
  ]) {
    const val = active.getAttribute(attr);
    if (val != null) return { selector: `[${attr}="${secCssEscape(val)}"]`, sel: null };
  }
  return null;
}

function restoreSecFocus(root, snap) {
  if (!snap) return;
  const target = root.querySelector(snap.selector);
  if (!(target instanceof HTMLElement)) return;
  target.focus({ preventScroll: true });
  if (snap.sel && (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement)) {
    const [start, end] = snap.sel;
    if (start != null && end != null) {
      try {
        target.setSelectionRange(start, end);
      } catch {}
    }
  }
}

function renderPanel(win) {
  const root = win.querySelector('#sechub-panel-root');
  if (!root) return;

  const prevRootScroll = root.scrollTop;
  const prevInnerPanel = root.querySelector('#sechub-panel');
  const prevPanelScroll = prevInnerPanel ? prevInnerPanel.scrollTop : 0;
  const focusSnap = captureSecFocus(root);

  let body;
  if (_loading && !_data) {
    body = html`<div class="sechub-loading">${t('sechub.loading', 'Loading security status…')}</div>`;
  } else if (_errorMsg && !_data) {
    body = html`<div class="sechub-error" role="alert">${_errorMsg}</div>`;
  } else {
    let tabBody;
    if (_activeTab === 'ransomware') tabBody = renderRansomwareTab();
    else if (_activeTab === 'malware') tabBody = renderMalwareTab();
    else if (_activeTab === 'network') tabBody = renderNetworkTab();
    else if (_activeTab === 'hardware') tabBody = renderHardwareTab();
    else tabBody = renderOverviewTab();
    body = html`
      ${_errorMsg ? html`<div class="sechub-error" role="alert">${_errorMsg}</div>` : ''}
      ${tabBody}
    `;
  }

  root.innerHTML = String(html`
    <div
      class="sechub-panel"
      role="tabpanel"
      id="sechub-panel"
      aria-labelledby="sechub-tab-${_activeTab}"
      tabindex="0"
    >
      ${body}
    </div>
  `);
  root.scrollTop = prevRootScroll;
  const nextInnerPanel = root.querySelector('#sechub-panel');
  if (nextInnerPanel) nextInnerPanel.scrollTop = prevPanelScroll;
  restoreSecFocus(root, focusSnap);
  mountFixes(win);
}

/** Suggested fixes under the container scan (later-security): its own module, words and sheet, loaded
 *  the first time the slot is drawn; it reads its list again after each summary. */
function mountFixes(win) {
  const slot = /** @type {HTMLElement | null} */ (win.querySelector('#sechub-fixes-root'));
  if (!slot) return;
  if (_fixesMod) {
    _fixesMod.mount(slot, _summaryStamp);
    return;
  }
  import('./app-fixes.js')
    .then((m) => {
      _fixesMod = m;
      const now = /** @type {HTMLElement | null} */ (win.querySelector('#sechub-fixes-root'));
      if (now) m.mount(now, _summaryStamp);
    })
    .catch(() => {});
}

function renderAll() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  renderTopBar(win);
  syncTabStrip(win);
  renderPanel(win);
}

function isLiveScanActive() {
  const d = _data;
  if (!d) return false;
  const ascanRunning = Boolean(d.hardware?.app_scan?.job);
  const mw = d.malware?.scanner;
  const clamStarting = Boolean(mw?.enabled && mw?.running && !mw?.ready);
  return ascanRunning || clamStarting;
}

function stopLivePoll() {
  if (_livePollTimer !== null) {
    clearTimeout(_livePollTimer);
    _livePollTimer = null;
  }
  _livePollTicks = 0;
}

function syncLivePoll() {
  if (!isSecurityActive() || !isLiveScanActive()) {
    stopLivePoll();
    return;
  }
  if (_livePollTimer !== null || _livePollTicks >= LIVE_POLL_MAX) return;
  _livePollTimer = setTimeout(() => {
    _livePollTimer = null;
    if (!isSecurityActive() || !isLiveScanActive()) {
      _livePollTicks = 0;
      return;
    }
    _livePollTicks += 1;
    if (!_loading && !_busy) void loadSummary({ silent: true });
    else syncLivePoll();
  }, LIVE_POLL_MS);
}

async function loadSummary(opts = null) {
  const silent = Boolean(opts && opts.silent);
  const keepCachedOnError = Boolean(opts && opts.keepCachedOnError);
  const seq = ++_loadSeq;
  const prevData = _data;
  const hadData = Boolean(prevData);
  const hadError = Boolean(_errorMsg);
  _loading = !(silent || (keepCachedOnError && hadData));
  if (_loading) renderAll();
  let changed = true;
  try {
    const res = await api.get('/api/security-hub/summary');
    if (seq !== _loadSeq || !isOpen()) return;
    writeSwr('security:summary', res);
    changed = !hadData || hadError || !keepCachedOnError || !isSwrSame(prevData, res);
    _data = res;
    _errorMsg = '';
    if (changed) _summaryStamp += 1;
    KibotoEventBus.emit('security:badge-refresh');
    void lookAtRestart();
  } catch (err) {
    if (seq !== _loadSeq || !isOpen()) return;
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (status === 403) invalidateSwrPrefix('security:');
    if (status === 401 || status === 403) {
      _data = null;
    } else if (keepCachedOnError && hadData) {
      changed = false;
      return;
    }
    _errorMsg =
      (/** @type {Error} */ (err) && /** @type {Error} */ (err).message) ||
      t('sechub.load_failed', 'Could not load security summary.');
  } finally {
    if (seq === _loadSeq && isOpen()) {
      const wasLoading = _loading;
      _loading = false;
      if (changed || wasLoading) renderAll();
      syncLivePoll();
    }
  }
}

async function runSecurityScan() {
  if (_busy) return;
  _busy = true;
  renderAll();
  try {
    const res = await api.post('/api/security-hub/scan', {});
    if (!isOpen()) return;
    if (_data && res && typeof res === 'object' && res.posture && res.overview) {
      _data = { ..._data, posture: res.posture, overview: res.overview };
      _errorMsg = '';
      _summaryStamp += 1;
      KibotoEventBus.emit('security:badge-refresh');
    } else {
      await loadSummary();
    }
    showToast(t('sechub.scan_complete', 'Security check complete.'), 'success');
  } catch (err) {
    if (/** @type {any} */ (err)?.status !== 428) {
      showToast(
        (/** @type {Error} */ (err) && /** @type {Error} */ (err).message) ||
          t('sechub.action_failed', 'Action failed.'),
        'error'
      );
    }
  } finally {
    _busy = false;
    if (isOpen()) {
      renderAll();
      syncLivePoll();
    }
  }
}

async function runAction(fn, okToast = '') {
  if (_busy) return;
  _busy = true;
  renderAll();
  try {
    await fn();
    if (okToast) showToast(okToast, 'success');
    await loadSummary();
  } catch (err) {
    if (/** @type {any} */ (err)?.status !== 428) {
      showToast(
        (/** @type {Error} */ (err) && /** @type {Error} */ (err).message) ||
          t('sechub.action_failed', 'Action failed.'),
        'error'
      );
    }
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

async function downloadReport(fmt) {
  if (_busy) return;
  _busy = true;
  renderAll();
  const url = `/api/security-hub/report?format=${encodeURIComponent(fmt)}`;
  const fallbackName = `kiboto-security-report.${fmt}`;
  try {
    const res = await api.request(url, { method: 'GET' });
    if (!res.ok) throw new Error(t('sechub.action_failed', 'Action failed.'));
    const blob = await res.blob();
    const disp = res.headers?.get?.('content-disposition') || '';
    const match = disp.match(/filename="?([^";]+)"?/);
    const filename = match && match[1] ? match[1] : fallbackName;
    const blobUrl = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = blobUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => window.URL.revokeObjectURL(blobUrl), 1000);
    showToast(t('sechub.export_ok', 'Report downloaded.'), 'success');
  } catch (err) {
    showToast(
      (/** @type {Error} */ (err) && /** @type {Error} */ (err).message) || t('sechub.action_failed', 'Action failed.'),
      'error'
    );
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

function selectTab(tab) {
  if (!TABS.includes(tab)) return;
  _activeTab = tab;
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  syncTabStrip(win);
  renderPanel(win);
  syncPhoneHeader(win);
}

function handleAction(action, win) {
  if (action === 'refresh') {
    loadSummary();
    return;
  }
  if (action === 'run-scan') {
    void runSecurityScan();
    return;
  }
  if (action === 'export-json') {
    downloadReport('json');
    return;
  }
  if (action === 'export-md') {
    downloadReport('md');
    return;
  }
  if (action === 'open-settings') {
    /** @type {any} */ (window).openManagementSection?.('mgmt-pane-security');
    return;
  }
  if (action === 'rg-test-alert') {
    runAction(() => api.post('/api/security/ransomware/test-alert', {}), t('sechub.rg_test_sent', 'Test alert sent.'));
    return;
  }
  if (action === 'revoke-other-sessions') {
    runAction(
      () => api.post('/api/security-hub/sessions/revoke-others', {}),
      t('sechub.saved', 'Security setting updated.')
    );
    return;
  }
  if (action === 'rg-unfreeze') {
    showDangerConfirm(
      t('sechub.rg_unfreeze_title', 'Unfreeze writable shares?'),
      t('sechub.rg_unfreeze_q', 'Make sure the infected device is disconnected before restoring write access.'),
      () =>
        runAction(
          () => api.post('/api/security/ransomware/unfreeze', {}),
          t('sechub.rg_unfrozen_ok', 'Write access restored.')
        ),
      null,
      { okText: t('sechub.rg_unfreeze', 'Unfreeze writes'), allowHtml: false }
    );
    return;
  }
  if (action === 'rg-enable') {
    runAction(
      () => api.put('/api/security/ransomware', { enabled: true }),
      t('sechub.saved', 'Security setting updated.')
    );
    return;
  }
  if (action === 'rg-disable') {
    showDangerConfirm(
      t('sechub.rg_off_title', 'Turn off Ransomware Guard?'),
      t('sechub.rg_off_q', 'Canary alerts and automatic share freeze will stop watching for ransomware.'),
      () =>
        runAction(
          () => api.put('/api/security/ransomware', { enabled: false }),
          t('sechub.saved', 'Security setting updated.')
        ),
      null,
      { okText: t('sechub.rg_turn_off', 'Turn off guard'), allowHtml: false }
    );
    return;
  }
  if (action === 'rg-canaries-on' || action === 'rg-canaries-off') {
    runAction(
      () => api.put('/api/security/ransomware', { canaries: action === 'rg-canaries-on' }),
      t('sechub.saved', 'Security setting updated.')
    );
    return;
  }
  if (action === 'mw-enable') {
    runAction(
      () => api.put('/api/security/malware-scan', { enabled: true }),
      t('sechub.saved', 'Security setting updated.')
    );
    return;
  }
  if (action === 'mw-disable') {
    showDangerConfirm(
      t('sechub.mw_off_title', 'Turn off malware scanner?'),
      t('sechub.mw_off_q', 'Incoming files will no longer be scanned by ClamAV.'),
      () =>
        runAction(
          () => api.put('/api/security/malware-scan', { enabled: false }),
          t('sechub.saved', 'Security setting updated.')
        ),
      null,
      { okText: t('sechub.mw_turn_off', 'Turn off scanner'), allowHtml: false }
    );
    return;
  }
  if (action === 'fw-enable') {
    const outside = _data?.network?.firewall?.outside || {};
    runAction(
      () => api.put('/api/security/firewall', { enabled: true, outside }),
      t('sechub.fw_trial_started', 'Firewall enabled for trial.')
    );
    return;
  }
  if (action === 'fw-disable') {
    const outside = _data?.network?.firewall?.outside || {};
    showDangerConfirm(
      t('sechub.fw_off_title', 'Turn off host firewall?'),
      t('sechub.fw_off_q', 'Network services will no longer be filtered by the Kiboto firewall.'),
      () =>
        runAction(
          () => api.put('/api/security/firewall', { enabled: false, outside }),
          t('sechub.saved', 'Security setting updated.')
        ),
      null,
      { okText: t('sechub.fw_turn_off', 'Turn off firewall'), allowHtml: false }
    );
    return;
  }
  if (action === 'fw-keep') {
    runAction(() => api.post('/api/security/firewall/keep', {}), t('sechub.fw_kept', 'Firewall kept enabled.'));
    return;
  }
  if (action === 'fw-back') {
    runAction(() => api.post('/api/security/firewall/back', {}), t('sechub.fw_reverted', 'Firewall turned back off.'));
    return;
  }
  if (action === 'ascan-on') {
    runAction(() => api.put('/api/docker/scan/settings', { on: true }), t('sechub.saved', 'Security setting updated.'));
    return;
  }
  if (action === 'ascan-off') {
    showDangerConfirm(
      t('sechub.ascan_off_title', 'Turn off container vulnerability scan?'),
      t('sechub.ascan_off_q', 'Installed container images will no longer be checked daily for known vulnerabilities.'),
      () =>
        runAction(
          () => api.put('/api/docker/scan/settings', { on: false }),
          t('sechub.saved', 'Security setting updated.')
        ),
      null,
      { okText: t('sechub.ascan_turn_off', 'Turn off scan'), allowHtml: false }
    );
    return;
  }
  if (action === 'ascan-now') {
    runAction(
      () => api.post('/api/docker/scan/now', {}),
      t('sechub.ascan_started', 'Container vulnerability scan started.')
    );
    return;
  }
  if (action === 'min') {
    hideWindow(win, 'min');
  } else if (action === 'max') {
    if (win.dataset.snapped === 'maximize') restoreWindowSnap?.(win, DOCK_ID);
    else applyWindowSnap?.(win, 'maximize', DOCK_ID);
  } else if (action === 'close') {
    closeSecurityApp();
  }
}

function wireEvents(win) {
  win.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement | null} */ (e.target);
    if (!el) return;

    const winCtl = el.closest('[data-shw]')?.getAttribute('data-shw');
    if (winCtl) {
      handleAction(winCtl, win);
      return;
    }

    const tabBtn = el.closest('[data-sh-tab]')?.getAttribute('data-sh-tab');
    if (tabBtn) {
      selectTab(/** @type {any} */ (tabBtn));
      return;
    }

    const jumpTab = el.closest('[data-sh-jump]')?.getAttribute('data-sh-jump');
    if (jumpTab) {
      selectTab(/** @type {any} */ (jumpTab));
      return;
    }

    const expApp = el.closest('[data-sh-app-access]')?.getAttribute('data-sh-app-access');
    if (expApp) {
      const fn = /** @type {any} */ (window).openAppAccess;
      if (typeof fn === 'function') {
        void fn(expApp);
      } else {
        void import('../app-access.js').then((m) => m.openAppAccess?.(expApp));
      }
      return;
    }

    const expTarget = el.closest('[data-sh-exp-target]')?.getAttribute('data-sh-exp-target');
    if (expTarget) {
      if (expTarget === 'tab:network') {
        selectTab('network');
      } else if (expTarget.startsWith('settings:')) {
        /** @type {any} */ (window).openManagementSection?.('mgmt-sec-network');
      }
      return;
    }

    const actionUrl = el.closest('[data-sh-action-url]')?.getAttribute('data-sh-action-url');
    if (actionUrl) {
      openActionUrl(actionUrl);
      return;
    }

    const fixId = el.closest('[data-sh-fix]')?.getAttribute('data-sh-fix');
    if (fixId) {
      runAction(
        () => api.post(`/api/system/security-posture/fix/${encodeURIComponent(fixId)}`, {}),
        t('sechub.saved', 'Security setting updated.')
      );
      return;
    }

    const baselineBtn = el.closest('[data-sh-baseline]')?.getAttribute('data-sh-baseline');
    if (baselineBtn) {
      runAction(
        () => api.put('/api/security-hub/policy', { baseline: baselineBtn }),
        t('sechub.saved', 'Security setting updated.')
      );
      return;
    }

    const snoozeToggle = el.closest('[data-sh-snooze-toggle]')?.getAttribute('data-sh-snooze-toggle');
    if (snoozeToggle) {
      _snoozeOpenId = _snoozeOpenId === snoozeToggle ? '' : snoozeToggle;
      _snoozeDays = '7';
      _snoozeReason = '';
      renderPanel(win);
      return;
    }

    const snoozeDaysBtn = el.closest('[data-sh-snooze-days]');
    if (snoozeDaysBtn) {
      _snoozeDays = snoozeDaysBtn.getAttribute('data-sh-snooze-days') ?? '';
      renderPanel(win);
      return;
    }

    if (el.closest('[data-sh-snooze-cancel]')) {
      _snoozeOpenId = '';
      _snoozeReason = '';
      renderPanel(win);
      return;
    }

    const snoozeSubmit = el.closest('[data-sh-snooze-submit]')?.getAttribute('data-sh-snooze-submit');
    if (snoozeSubmit) {
      const days = _snoozeDays ? Number(_snoozeDays) : null;
      const reason = _snoozeReason.trim();
      runAction(
        async () => {
          await api.post(`/api/security-hub/checks/${encodeURIComponent(snoozeSubmit)}/snooze`, { days, reason });
          _snoozeOpenId = '';
          _snoozeReason = '';
        },
        t('sechub.saved', 'Security setting updated.')
      );
      return;
    }

    const unsnoozeId = el.closest('[data-sh-unsnooze]')?.getAttribute('data-sh-unsnooze');
    if (unsnoozeId) {
      runAction(
        () => api.delete(`/api/security-hub/checks/${encodeURIComponent(unsnoozeId)}/snooze`),
        t('sechub.saved', 'Security setting updated.')
      );
      return;
    }

    const filterBtn = el.closest('[data-sh-port-filter]')?.getAttribute('data-sh-port-filter');
    if (filterBtn) {
      _portFilter = filterBtn;
      renderPanel(win);
      return;
    }

    const blockFilterBtn = el.closest('[data-sh-block-filter]')?.getAttribute('data-sh-block-filter');
    if (blockFilterBtn) {
      _blockFilter = blockFilterBtn;
      for (const btn of win.querySelectorAll('[data-sh-block-filter]')) {
        const active = btn.getAttribute('data-sh-block-filter') === _blockFilter;
        btn.classList.toggle('is-active', active);
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      }
      const box = win.querySelector('#sechub-blocks-list');
      if (box) box.innerHTML = String(renderBlocksList(_data?.network?.ip_blocks || []));
      return;
    }

    const allowMyIp = el.closest('[data-sh-allow-my-ip]')?.getAttribute('data-sh-allow-my-ip');
    if (allowMyIp) {
      runAction(
        () => api.post('/api/security/ip-allowlist', { cidr: allowMyIp, note: 'Admin IP' }),
        t('sechub.saved', 'Security setting updated.')
      );
      return;
    }

    const allowRemove = el.closest('[data-sh-allowlist-remove]')?.getAttribute('data-sh-allowlist-remove');
    if (allowRemove) {
      runAction(
        () => api.delete(`/api/security/ip-allowlist/${encodeURIComponent(allowRemove)}`),
        t('sechub.saved', 'Security setting updated.')
      );
      return;
    }

    const revokeBtn = el.closest('[data-sh-revoke-session]');
    if (revokeBtn) {
      const sid = revokeBtn.getAttribute('data-sh-revoke-session') || '';
      const user = revokeBtn.getAttribute('data-sh-revoke-user') || '';
      const device = revokeBtn.getAttribute('data-sh-revoke-device') || sid;
      const isOther = revokeBtn.getAttribute('data-sh-revoke-other') === '1';
      const doRevoke = () =>
        runAction(
          () => api.delete(`/api/security-hub/sessions/${encodeURIComponent(sid)}`),
          t('sechub.saved', 'Security setting updated.')
        );
      if (isOther) {
        showDangerConfirm(
          t('sechub.session_confirm_title', 'Sign out session?'),
          t('sechub.session_confirm_q', 'Sign out {user} on {device}?', { user, device }),
          doRevoke,
          null,
          { okText: t('sechub.session_signout', 'Sign out'), allowHtml: false }
        );
      } else {
        doRevoke();
      }
      return;
    }

    const act = el.closest('[data-sh-act]')?.getAttribute('data-sh-act');
    if (act) {
      handleAction(act, win);
      return;
    }

    const restoreId = el.closest('[data-sh-mw-restore]')?.getAttribute('data-sh-mw-restore');
    if (restoreId) {
      runAction(
        () => api.post(`/api/security/malware-scan/quarantine/${encodeURIComponent(restoreId)}/restore`, {}),
        t('sechub.mw_restored', 'File restored from quarantine.')
      );
      return;
    }

    const delBtn = el.closest('[data-sh-mw-delete]');
    if (delBtn) {
      const delId = delBtn.getAttribute('data-sh-mw-delete') || '';
      const delName = delBtn.getAttribute('data-sh-mw-name') || delId;
      showDangerConfirm(
        t('sechub.mw_delete_title', 'Delete quarantined file?'),
        t('sechub.mw_delete_q', '{name} will be permanently deleted and cannot be recovered.', { name: delName }),
        () =>
          runAction(
            () => api.delete(`/api/security/malware-scan/quarantine/${encodeURIComponent(delId)}`, { confirmed: true }),
            t('sechub.mw_deleted', 'Quarantined file deleted.')
          ),
        null,
        { okText: t('sechub.mw_delete', 'Delete'), allowHtml: false }
      );
      return;
    }

    const unblockIp = el.closest('[data-sh-unblock]')?.getAttribute('data-sh-unblock');
    if (unblockIp) {
      runAction(
        () => api.delete(`/api/security/ip-blocks/${encodeURIComponent(unblockIp)}`),
        t('sechub.unblocked', 'Unblocked {ip}.', { ip: unblockIp })
      );
      return;
    }

    const quickBlock = el.closest('[data-sh-quick-block]')?.getAttribute('data-sh-quick-block');
    if (quickBlock) {
      showDangerConfirm(
        t('sechub.block_confirm_title', 'Block IP address?'),
        t('sechub.block_confirm_q', 'Block {ip} from reaching Kiboto for 24 hours?', { ip: quickBlock }),
        () =>
          runAction(
            () => api.post('/api/security/ip-blocks', { ip: quickBlock, reason: 'Failed sign-ins', hours: 24 }),
            t('sechub.blocked_ok', 'Blocked {ip}.', { ip: quickBlock })
          ),
        null,
        { okText: t('sechub.block_ip', 'Block IP'), allowHtml: false }
      );
    }
  });

  win.addEventListener(
    'toggle',
    (e) => {
      const el = e.target;
      if (el instanceof HTMLDetailsElement && el.classList.contains('sec-audit-fold')) {
        _auditFoldOpen = el.open;
      }
    },
    true
  );

  win.addEventListener('change', (e) => {
    const input = /** @type {HTMLInputElement | null} */ (e.target);
    if (!input) return;
    const kind = input.getAttribute('data-sh-mw-kind');
    if (kind) {
      if (_busy) return;
      runAction(() => api.put('/api/security/malware-scan', { [kind]: input.checked }));
    }
  });

  win.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement | HTMLSelectElement | null} */ (e.target);
    if (!el) return;
    if (el.getAttribute('data-sh-snooze-reason')) {
      _snoozeReason = el.value;
      return;
    }
    if (el.id === 'sechub-block-search') {
      _blockSearch = el.value;
      if (_blockSearchTimer !== null) clearTimeout(_blockSearchTimer);
      _blockSearchTimer = setTimeout(() => {
        _blockSearchTimer = null;
        const curWin = document.getElementById(WIN_ID);
        const box = curWin?.querySelector('#sechub-blocks-list');
        if (box) box.innerHTML = String(renderBlocksList(_data?.network?.ip_blocks || []));
      }, 120);
      return;
    }
    if (el.closest('#sechub-allowlist-form')) {
      if (el.name === 'cidr') _allowCidr = el.value;
      if (el.name === 'note') _allowNote = el.value;
      return;
    }
    if (!el.closest('#sechub-block-form')) return;
    if (el.name === 'ip') _blockIp = el.value;
    if (el.name === 'reason') _blockReason = el.value;
    if (el.name === 'hours') _blockHours = el.value;
  });

  win.addEventListener('submit', (e) => {
    const form = /** @type {HTMLFormElement | null} */ (e.target);
    if (!form) return;

    if (form.id === 'sechub-block-form') {
      e.preventDefault();
      const ip = _blockIp.trim();
      if (!ip) return;
      const reason = _blockReason.trim() || 'blocked by an admin';
      const hours = _blockHours ? Number(_blockHours) : null;
      runAction(
        async () => {
          await api.post('/api/security/ip-blocks', { ip, reason, hours });
          _blockIp = '';
          _blockReason = '';
        },
        t('sechub.blocked_ok', 'Blocked {ip}.', { ip })
      );
      return;
    }

    if (form.id === 'sechub-ip-policy-form') {
      e.preventDefault();
      const fd = new FormData(form);
      const enabledEl = /** @type {HTMLInputElement | null} */ (form.querySelector('input[name="auto_block_enabled"]'));
      const payload = {
        auto_block_enabled: Boolean(enabledEl?.checked),
        fail_limit: Number(fd.get('fail_limit') || 20),
        fail_window_minutes: Number(fd.get('fail_window_minutes') || 15),
        block_hours: Number(fd.get('block_hours') || 1),
      };
      runAction(
        () => api.put('/api/security/ip-block-policy', payload),
        t('sechub.saved', 'Security setting updated.')
      );
      return;
    }

    if (form.id === 'sechub-allowlist-form') {
      e.preventDefault();
      const cidr = _allowCidr.trim();
      if (!cidr) return;
      const note = _allowNote.trim();
      runAction(
        async () => {
          await api.post('/api/security/ip-allowlist', { cidr, note });
          _allowCidr = '';
          _allowNote = '';
        },
        t('sechub.saved', 'Security setting updated.')
      );
      return;
    }

    if (form.id === 'sechub-rg-thresholds-form') {
      e.preventDefault();
      const fd = new FormData(form);
      const payload = {
        rename_delete_limit: Number(fd.get('rename_delete_limit') || 25),
        suspicious_limit: Number(fd.get('suspicious_limit') || 5),
      };
      runAction(() => api.put('/api/security/ransomware', payload), t('sechub.saved', 'Security setting updated.'));
      return;
    }

    if (form.id === 'sechub-schedule-form') {
      e.preventDefault();
      const fd = new FormData(form);
      const enabledEl = /** @type {HTMLInputElement | null} */ (form.querySelector('input[name="enabled"]'));
      const notifyEl = /** @type {HTMLInputElement | null} */ (form.querySelector('input[name="notify_on_drop"]'));
      const payload = {
        enabled: Boolean(enabledEl?.checked),
        interval_hours: Number(fd.get('interval_hours') || 24),
        notify_on_drop: Boolean(notifyEl?.checked),
      };
      runAction(() => api.put('/api/security-hub/schedule', payload), t('sechub.saved', 'Security setting updated.'));
    }
  });

  const tablist = win.querySelector('#sechub-tablist');
  if (tablist) {
    tablist.addEventListener('keydown', (e) => {
      const ke = /** @type {KeyboardEvent} */ (e);
      const idx = TABS.indexOf(_activeTab);
      let nextIdx = -1;
      if (ke.key === 'ArrowRight') nextIdx = (idx + 1) % TABS.length;
      else if (ke.key === 'ArrowLeft') nextIdx = (idx - 1 + TABS.length) % TABS.length;
      else if (ke.key === 'Home') nextIdx = 0;
      else if (ke.key === 'End') nextIdx = TABS.length - 1;
      if (nextIdx < 0) return;
      ke.preventDefault();
      const nextTab = TABS[nextIdx];
      selectTab(nextTab);
      const nextBtn = /** @type {HTMLElement | null} */ (win.querySelector(`#sechub-tab-${nextTab}`));
      nextBtn?.focus();
    });
  }
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  const ctl = (act, cls, key, words) =>
    html`<button
      type="button"
      class="win-btn ${cls}"
      data-shw="${act}"
      title="${t(key, words)}"
      data-i18n-title="${key}"
      aria-label="${t(key, words)}"
      data-i18n-aria-label="${key}"
    ></button>`;

  const tabButtons = TABS.map(
    (tab) => html`<button
      type="button"
      class="sechub-tab ${tab === _activeTab ? 'is-active' : ''}"
      role="tab"
      id="sechub-tab-${tab}"
      data-sh-tab="${tab}"
      aria-selected="${tab === _activeTab ? 'true' : 'false'}"
      aria-controls="sechub-panel"
      tabindex="${tab === _activeTab ? '0' : '-1'}"
    >
      <span class="sechub-tab-label">${tabLabel(tab)}</span>
      <span class="sechub-tab-badge hidden" hidden aria-hidden="true"></span>
    </button>`
  );

  document.body.insertAdjacentHTML(
    'beforeend',
    String(html`<div
      id="${WIN_ID}"
      class="os-window security-hub-window"
      role="dialog"
      aria-labelledby="sechub-win-title"
      data-phone-head="1"
    >
      <div class="os-window-header">
        <div class="os-window-title">
          <svg class="ic sechub-ic" aria-hidden="true"><use href="${ICON}" /></svg>
          <span id="sechub-win-title" data-i18n="sechub.title">${appTitle()}</span>
        </div>
        <div class="os-window-controls">
          ${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}
          ${ctl('max', 'max-btn', 'ui.maximize', 'Maximize')}
          ${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}
        </div>
      </div>
      <div class="sechub-shell">
        <header class="sechub-top" id="sechub-top"></header>
        <div
          class="sechub-tablist"
          id="sechub-tablist"
          role="tablist"
          aria-label="${t('sechub.tabs_aria', 'Security sections')}"
          data-side-scroll="1"
        >
          ${tabButtons}
        </div>
        <div class="sechub-panel-root" id="sechub-panel-root"></div>
      </div>
    </div>`)
  );

  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr, DOCK_ID);
  const tablist = /** @type {HTMLElement | null} */ (win.querySelector('#sechub-tablist'));
  if (tablist) {
    const chipBar = attachFilterChipBar(tablist);
    _stopSideScroll = () => chipBar.destroy();
  }
  const panelRoot = /** @type {HTMLElement | null} */ (win.querySelector('#sechub-panel-root'));
  if (panelRoot) _stopTableCards = attachMobileCardTables(panelRoot, 'table.kb-datatable, .sechub-table');
  const handleActiveStateChange = () => {
    if (!isOpen()) return;
    if (!isSecurityActive()) {
      stopLivePoll();
      return;
    }
    syncLivePoll();
    if ((_deferredRefresh || isLiveScanActive()) && !_loading && !_busy) {
      _deferredRefresh = false;
      void loadSummary({ silent: true });
    }
  };
  if (typeof document !== 'undefined' && !_onVisibilityChange) {
    _onVisibilityChange = handleActiveStateChange;
    document.addEventListener('visibilitychange', _onVisibilityChange);
  }
  if (typeof MutationObserver !== 'undefined' && !_winStateObserver) {
    let wasActive = isSecurityActive();
    _winStateObserver = new MutationObserver(() => {
      const nowActive = isSecurityActive();
      if (nowActive === wasActive) return;
      wasActive = nowActive;
      handleActiveStateChange();
    });
    _winStateObserver.observe(win, {
      subtree: false,
      attributes: true,
      attributeFilter: ['class', 'style', 'hidden', 'inert'],
    });
  }
  /** @type {any} */ (win).pageBack = () => {
    if (_snoozeOpenId) {
      _snoozeOpenId = '';
      _snoozeReason = '';
      renderAll();
      return true;
    }
    if (_activeTab !== 'overview') {
      selectTab('overview');
      return true;
    }
    return false;
  };
  wireEvents(win);
  return win;
}

const MORE_ICON_HTML =
  '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>';

function openSecurityMoreSheet(win) {
  const items = [];
  win.querySelectorAll('#sechub-top [data-sh-act]').forEach((btn) => {
    const act = btn.getAttribute('data-sh-act') || '';
    if (!act || act === 'close' || act === 'min' || act === 'max') return;
    items.push({
      label: btn.textContent?.trim() || act,
      iconHref: act.includes('export')
        ? '/zi-sprite.svg#zi-download'
        : act.includes('scan')
          ? '/zi-sprite.svg#zi-shield'
          : '/zi-sprite.svg#zi-refresh-cw',
      onClick: () => handleAction(act, win),
    });
  });
  if (!items.length) {
    items.push({
      label: t('sechub.refresh', 'Refresh'),
      iconHref: '/zi-sprite.svg#zi-refresh-cw',
      onClick: () => handleAction('refresh', win),
    });
  }
  openMobileSheet({ title: appTitle(), items });
}

function syncPhoneHeader(win) {
  if (
    !document.body?.classList.contains('phone-shell') ||
    !win ||
    win.hidden ||
    !win.classList.contains('open') ||
    win.classList.contains('window-minimized')
  )
    return;
  const shell = /** @type {any} */ (window).kibotoPhoneShell;
  if (!shell?.setHeader) return;
  const sub = _activeTab !== 'overview';
  shell.setHeader({
    pageId: WIN_ID,
    title: appTitle(),
    backLabel: sub ? appTitle() : '',
    onBack: sub ? () => selectTab('overview') : null,
    actions: [
      {
        id: 'sec-refresh',
        iconHref: '/zi-sprite.svg#zi-refresh-cw',
        ariaLabel: t('sechub.refresh', 'Refresh'),
        onClick: () => {
          const scanBtn = /** @type {HTMLElement | null} */ (
            win.querySelector('#sechub-top [data-sh-act="run-scan"], #sechub-top [data-sh-act="refresh"]')
          );
          if (scanBtn) scanBtn.click();
          else handleAction('refresh', win);
        },
      },
      {
        id: 'sec-more',
        iconHtml: MORE_ICON_HTML,
        ariaLabel: t('dhh.more', 'More'),
        onClick: () => openSecurityMoreSheet(win),
      },
    ],
  });
}

function showWindow() {
  const win = ensureWindow();
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]?.el) d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = closeSecurityApp;
    d.restore?.(DOCK_ID);
  }
  bringToFront?.(win);
  syncPhoneHeader(win);
  return win;
}

/**
 * Opens the standalone Security Hub window (admin-only).
 * @param {{ tab?: 'overview' | 'ransomware' | 'malware' | 'network' | 'hardware' } | null} [opts]
 */
export async function openSecurityApp(opts = null) {
  const user = currentUser();
  if (!user || !canOpen('security-hub', user)) return;
  if (opts?.tab && TABS.includes(opts.tab)) {
    _activeTab = opts.tab;
  }
  showWindow();
  if (!_unsubJobs) {
    const onJobs = () => {
      if (!isOpen() || !isLiveScanActive()) return;
      if (!isSecurityActive()) {
        _deferredRefresh = true;
        return;
      }
      if (!_loading && !_busy) void loadSummary({ silent: true });
    };
    const off = KibotoEventBus.on('jobs:updated', onJobs);
    _unsubJobs = typeof off === 'function' ? off : () => KibotoEventBus.off('jobs:updated', onJobs);
  }
  if (!_unsubRefresh) {
    const onRefresh = () => {
      if (!isOpen()) return;
      if (!isSecurityActive()) {
        _deferredRefresh = true;
        return;
      }
      if (!_loading && !_busy) void loadSummary({ silent: true });
    };
    const off = KibotoEventBus.on('security:summary-refresh', onRefresh);
    _unsubRefresh = typeof off === 'function' ? off : () => KibotoEventBus.off('security:summary-refresh', onRefresh);
  }
  if (!opts?.tab) applyPendingAppState(DOCK_ID);
  let hasCached = false;
  if (!_data) {
    const cached = readSwr('security:summary')?.data;
    if (cached && typeof cached === 'object') {
      _data = cached;
      hasCached = true;
      renderAll();
    }
  }
  await loadSummary({ keepCachedOnError: hasCached });
}

if (typeof window !== 'undefined') {
  window.addEventListener('kiboto:lang-changed', () => {
    if (isOpen()) renderAll();
  });
}

export default { openSecurityApp, closeSecurityApp };
setStateHooks(DOCK_ID, {
  serializeState: () => ({
    v: 1,
    tab: _activeTab,
    portFilter: String(_portFilter || 'all'),
    blockFilter: String(_blockFilter || 'all'),
    blockSearch: String(_blockSearch || '').slice(0, 120),
  }),
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    if (typeof snap.tab === 'string' && TABS.includes(/** @type {any} */ (snap.tab))) {
      _activeTab = /** @type {any} */ (snap.tab);
    }
    if (typeof snap.portFilter === 'string' && VALID_PORT_FILTERS.has(snap.portFilter)) {
      _portFilter = snap.portFilter;
    }
    if (typeof snap.blockFilter === 'string' && VALID_BLOCK_FILTERS.has(snap.blockFilter)) {
      _blockFilter = snap.blockFilter;
    }
    if (typeof snap.blockSearch === 'string') _blockSearch = snap.blockSearch.slice(0, 120);
    const win = document.getElementById(WIN_ID);
    if (win?.classList?.contains('open')) {
      syncTabStrip(win);
      renderPanel(win);
    }
  },
});
