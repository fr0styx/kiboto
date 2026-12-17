/**
 * Built-in standalone Security Hub app (Wave 2).
 * Consolidates Security Advisor posture, OS security updates, Ransomware Guard,
 * ClamAV Malware & Quarantine, Firewall / IP blocks / Listening ports / Failed sign-ins,
 * and Hardware Security (TPM 2.0, Secure Boot, CPU crypto) + Container Vulnerability Scan.
 * Lazy-loaded on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatDateTime, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import '../../styles/security-lazy.css';

await loadTexts('security');

export const WIN_ID = 'security-hub-window';
export const DOCK_ID = 'security-hub';
export const ICON = '#i-security-hub';

const TABS = /** @type {const} */ (['overview', 'ransomware', 'malware', 'network', 'hardware']);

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
let _portFilter = 'all';
let _blockIp = '';
let _blockReason = '';
let _blockHours = '24';

function isOpen() {
  const win = document.getElementById(WIN_ID);
  return Boolean(win && win.classList.contains('open'));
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

function hideWindow(win, how) {
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

export function closeSecurityApp() {
  const win = document.getElementById(WIN_ID);
  _loadSeq += 1;
  _data = null;
  _activeTab = 'overview';
  _loading = false;
  _busy = false;
  _errorMsg = '';
  _portFilter = 'all';
  _blockIp = '';
  _blockReason = '';
  _blockHours = '24';
  if (!win) return;
  hideWindow(win, 'close');
  win.remove();
}

function tabCounts() {
  const d = _data;
  if (!d) return { overview: 0, ransomware: 0, malware: 0, network: 0, hardware: 0 };
  const issues = (d.overview?.advisor?.issues || []).length;
  const rgAlert = d.ransomware?.guard?.frozen ? 1 : 0;
  const qCount = (d.malware?.scanner?.quarantine || []).length;
  const blocks = (d.network?.ip_blocks || []).length;
  const seriousApps = (d.hardware?.app_scan?.apps || []).filter((a) => a.serious).length;
  const sbWait = d.hardware?.secure_boot_status === 'waiting' ? 1 : 0;
  return {
    overview: issues,
    ransomware: rgAlert,
    malware: qCount,
    network: blocks,
    hardware: seriousApps + sbWait,
  };
}

function syncTabStrip(win) {
  const counts = tabCounts();
  for (const tab of TABS) {
    const btn = /** @type {HTMLButtonElement | null} */ (win.querySelector(`#sechub-tab-${tab}`));
    if (!btn) continue;
    const active = tab === _activeTab;
    btn.setAttribute('aria-selected', active ? 'true' : 'false');
    btn.setAttribute('tabindex', active ? '0' : '-1');
    btn.classList.toggle('is-active', active);
    const badge = /** @type {HTMLElement | null} */ (btn.querySelector('.sechub-tab-badge'));
    const n = counts[tab] || 0;
    if (badge) {
      badge.textContent = n > 0 ? formatNumber(n) : '';
      badge.hidden = n === 0;
      badge.classList.toggle('hidden', n === 0);
      badge.classList.toggle('is-crit', tab === 'ransomware' || tab === 'malware');
      badge.classList.toggle('is-warn', tab !== 'ransomware' && tab !== 'malware' && n > 0);
    }
  }
}

function renderHero(win) {
  const hero = win.querySelector('#sechub-hero');
  if (!hero) return;
  const p = _data?.posture;
  const status = p?.status || 'ok';
  const score = p ? formatNumber(p.score) : '—';
  const grade = p?.grade || '';
  const att = Number(p?.attention_count || 0);
  const attText =
    att > 0
      ? t('sechub.attention_count', '{count, plural, one {# item needs attention} other {# items need attention}}', {
          count: att,
        })
      : t('sechub.all_clear', 'No urgent security issues found.');
  const refreshTitle = _loading
    ? t('sechub.refreshing_tip', 'Refreshing security summary…')
    : t('sechub.refresh_tip', 'Refresh security posture and checks');

  hero.innerHTML = String(html`
    <div class="sechub-hero-left">
      <div class="sechub-score-ring is-${status}" aria-label="${t('sechub.score_aria', 'Security score')}">
        ${score}${grade ? ` ${grade}` : ''}
      </div>
      <div class="sechub-hero-meta">
        <h2 class="sechub-hero-title">
          <span>${t('sechub.posture_heading', 'Security Posture')}</span>
          <span class="sechub-pill ${statusPillClass(status)}">${postureLabel(status)}</span>
        </h2>
        <p class="sechub-hero-sub">${attText}</p>
      </div>
    </div>
    <div class="sechub-hero-actions">
      <button
        type="button"
        class="sechub-btn"
        data-sh-act="refresh"
        title="${refreshTitle}"
        ${_loading ? raw('disabled') : raw('')}
      >
        ${_loading ? t('sechub.refreshing', 'Refreshing…') : t('sechub.refresh', 'Refresh')}
      </button>
      <button
        type="button"
        class="sechub-btn is-primary"
        data-sh-act="open-settings"
        title="${t('sechub.open_settings_tip', 'Open advanced Security settings in Settings')}"
      >
        ${t('sechub.open_settings', 'Settings → Security')}
      </button>
    </div>
  `);
}

function renderOverviewTab() {
  const ov = _data?.overview || {};
  const advisor = ov.advisor || {};
  const checks = Array.isArray(advisor.checks) ? advisor.checks : [];
  const alerts = Array.isArray(ov.alerts) ? ov.alerts : [];
  const updates = ov.updates || {};
  const mfaRoles = Array.isArray(ov.mfa_required_roles) ? ov.mfa_required_roles : [];

  const checkCountText = t('sechub.checks_count', '{count, plural, one {# check} other {# checks}}', {
    count: checks.length,
  });

  const checksHtml = checks.length
    ? html`<ul class="sechub-list">
        ${checks.map((c) => {
          const badge = advisorCheckBadge(c);
          const detailText = c.details || c.message || c.detail || '';
          return html`<li class="sechub-list-item">
            <div class="sechub-item-main">
              <span class="sechub-item-title">${c.name || c.title || c.id || ''}</span>
              ${detailText ? html`<span class="sechub-item-meta">${detailText}</span>` : ''}
            </div>
            <span class="sechub-pill ${badge.cls}">${badge.label}</span>
          </li>`;
        })}
      </ul>`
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
            <span class="sechub-pill ${statusPillClass(ev.level || ev.status)}">${ev.status || ev.level}</span>
          </li>`
        )}
      </ul>`
    : html`<p class="sechub-empty">${t('sechub.no_alerts', 'No recent security alerts.')}</p>`;

  const updateStatePill = updates.failed
    ? html`<span class="sechub-pill is-crit">${t('sechub.updates_failed', 'Install failed')}</span>`
    : updates.restart_needed
      ? html`<span class="sechub-pill is-warn">${t('sechub.updates_restart', 'Restart needed')}</span>`
      : updates.on
        ? html`<span class="sechub-pill is-ok">${t('sechub.state_on', 'On')}</span>`
        : html`<span class="sechub-pill is-muted">${t('sechub.state_off', 'Off')}</span>`;

  return html`
    <div class="sechub-grid">
      <section class="sechub-card" aria-label="${t('sechub.updates_title', 'OS Security Updates')}">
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
        </div>
        ${
          updates.restart_needed
            ? html`<div class="sechub-banner is-warn">
              <div>
                <p class="sechub-banner-title">${t('sechub.updates_restart_title', 'Restart to finish security updates')}</p>
                <p class="sechub-banner-desc">${(updates.restart_packages || []).join(', ')}</p>
              </div>
            </div>`
            : ''
        }
        ${
          updates.kernel_without_zfs
            ? html`<div class="sechub-banner is-warn">
              <div>
                <p class="sechub-banner-title">${t('sechub.updates_kernel_wait', 'Kernel waiting for ZFS support')}</p>
                <p class="sechub-banner-desc">${updates.kernel_without_zfs}</p>
              </div>
            </div>`
            : ''
        }
      </section>

      <section class="sechub-card" aria-label="${t('sechub.quick_actions_title', 'Policy & Quick Actions')}">
        <div class="sechub-card-head">
          <h3 class="sechub-card-title">${t('sechub.quick_actions_title', 'Policy & Quick Actions')}</h3>
        </div>
        <div class="sechub-kv-grid">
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
        <div class="sechub-btn-row">
          <button type="button" class="sechub-btn" data-sh-jump="ransomware">
            ${t('sechub.tab_ransomware', 'Ransomware Guard')}
          </button>
          <button type="button" class="sechub-btn" data-sh-jump="malware">
            ${t('sechub.tab_malware', 'Malware & Quarantine')}
          </button>
          <button type="button" class="sechub-btn" data-sh-jump="network">
            ${t('sechub.tab_network', 'Network & Access')}
          </button>
          <button type="button" class="sechub-btn" data-sh-jump="hardware">
            ${t('sechub.tab_hardware', 'Apps & Hardware')}
          </button>
        </div>
      </section>
    </div>

    <section class="sechub-card" aria-label="${t('sechub.advisor_title', 'Security Advisor Checks')}">
      <div class="sechub-card-head">
        <h3 class="sechub-card-title">${t('sechub.advisor_title', 'Security Advisor Checks')}</h3>
        <span class="sechub-pill is-muted">${checkCountText}</span>
      </div>
      ${checksHtml}
    </section>

    <section class="sechub-card" aria-label="${t('sechub.alerts_title', 'Recent Security Alerts')}">
      <div class="sechub-card-head">
        <h3 class="sechub-card-title">${t('sechub.alerts_title', 'Recent Security Alerts')}</h3>
      </div>
      ${alertsHtml}
    </section>
  `;
}

function renderRansomwareTab() {
  const rg = _data?.ransomware?.guard || {};
  const events = Array.isArray(_data?.ransomware?.events) ? _data.ransomware.events : [];
  const canaryText = t('sechub.rg_canaries_count', '{count, plural, one {# canary file} other {# canary files}}', {
    count: Number(rg.canary_count || 0),
  });
  const busyTip = t('sechub.busy_tip', 'Applying change…');

  const frozenBanner = rg.frozen
    ? html`<div class="sechub-banner is-crit" role="alert">
        <div>
          <p class="sechub-banner-title">${t('sechub.rg_frozen_title', 'Shares are frozen due to suspected ransomware')}</p>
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
            <span class="sechub-pill ${statusPillClass(ev.level || ev.status)}">${ev.status || ev.level}</span>
          </li>`
        )}
      </ul>`
    : html`<p class="sechub-empty">${t('sechub.rg_no_events', 'No ransomware guard events recorded.')}</p>`;

  return html`
    ${frozenBanner}
    <section class="sechub-card" aria-label="${t('sechub.tab_ransomware', 'Ransomware Guard')}">
      <div class="sechub-card-head">
        <div>
          <h3 class="sechub-card-title">${t('sechub.tab_ransomware', 'Ransomware Guard')}</h3>
          <p class="sechub-card-sub">
            ${t(
              'sechub.rg_desc',
              'Monitors canary files and rapid renames or deletes without waking sleeping drives, freezing writable shares if ransomware is detected.'
            )}
          </p>
        </div>
        <span class="sechub-pill ${rg.frozen ? 'is-crit' : rg.enabled ? 'is-ok' : 'is-muted'}">
          ${
            rg.frozen
              ? t('sechub.rg_state_frozen', 'Frozen')
              : rg.enabled
                ? t('sechub.state_active', 'Active')
                : t('sechub.state_off', 'Off')
          }
        </span>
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
          <span class="sechub-kv-val">${formatNumber(rg.rename_delete_limit || 0)}</span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.rg_suspicious_limit', 'Suspicious extension limit')}</span>
          <span class="sechub-kv-val">${formatNumber(rg.suspicious_limit || 0)}</span>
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
      </div>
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
    ? html`<ul class="sechub-list">
        ${quarantine.map(
          (item) => html`<li class="sechub-list-item">
            <div class="sechub-item-main">
              <span class="sechub-item-title">${item.name || item.id}</span>
              <span class="sechub-item-meta">
                ${[item.threat, item.path, fmtWhen(item.at)].filter(Boolean).join(' · ')}
              </span>
            </div>
            <div class="sechub-btn-row">
              <button
                type="button"
                class="sechub-btn"
                data-sh-mw-restore="${item.id}"
                title="${_busy ? busyTip : t('sechub.mw_restore_tip', 'Restore this file from quarantine')}"
                ${_busy ? raw('disabled') : raw('')}
              >
                ${t('sechub.mw_restore', 'Restore')}
              </button>
              <button
                type="button"
                class="sechub-btn is-danger"
                data-sh-mw-delete="${item.id}"
                data-sh-mw-name="${item.name || item.id}"
                title="${_busy ? busyTip : t('sechub.mw_delete_tip', 'Permanently delete this quarantined file')}"
                ${_busy ? raw('disabled') : raw('')}
              >
                ${t('sechub.mw_delete', 'Delete')}
              </button>
            </div>
          </li>`
        )}
      </ul>`
    : html`<p class="sechub-empty">${t('sechub.mw_q_empty', 'Quarantine is empty.')}</p>`;

  return html`
    <section class="sechub-card" aria-label="${t('sechub.mw_title', 'ClamAV Malware Scanner')}">
      <div class="sechub-card-head">
        <div>
          <h3 class="sechub-card-title">${t('sechub.mw_title', 'ClamAV Malware Scanner')}</h3>
          <p class="sechub-card-sub">
            ${t(
              'sechub.mw_desc',
              'Scans incoming files with ClamAV and isolates flagged threats in quarantine without scanning existing library disks.'
            )}
          </p>
        </div>
        <span class="sechub-pill ${statusCls}">${statusText}</span>
      </div>

      <div class="sechub-kv-grid">
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.mw_signatures', 'Signatures')}</span>
          <span class="sechub-kv-val sechub-mono">${mw.signatures || '—'}</span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.mw_scanned', 'Scanned')}</span>
          <span class="sechub-kv-val">${formatNumber(mw.scanned || 0)}</span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.mw_found', 'Threats found')}</span>
          <span class="sechub-kv-val">${formatNumber(mw.found || 0)}</span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.mw_limit', 'Max file size')}</span>
          <span class="sechub-kv-val">${formatNumber(mw.limit_mb || 25)} MB</span>
        </div>
      </div>

      ${
        mw.enabled
          ? html`<div class="sechub-list">
            <label class="sechub-check-row">
              <input type="checkbox" data-sh-mw-kind="upload_link" ${kinds.upload_link ? raw('checked') : raw('')} />
              <span>${t('sechub.mw_kind_link', 'Files sent through upload links')}</span>
            </label>
            <label class="sechub-check-row">
              <input type="checkbox" data-sh-mw-kind="inbox" ${kinds.inbox ? raw('checked') : raw('')} />
              <span>${t('sechub.mw_kind_inbox', 'Files shared into Inbox from phones')}</span>
            </label>
            <label class="sechub-check-row">
              <input type="checkbox" data-sh-mw-kind="upload" ${kinds.upload ? raw('checked') : raw('')} />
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
        <span class="sechub-pill ${quarantine.length ? 'is-crit' : 'is-ok'}">${qCountText}</span>
      </div>
      ${qHtml}
    </section>
  `;
}

function renderNetworkTab() {
  const net = _data?.network || {};
  const fw = net.firewall || {};
  const blocks = Array.isArray(net.ip_blocks) ? net.ip_blocks : [];
  const portsInfo = net.listening_ports || {};
  const allPorts = Array.isArray(portsInfo.ports) ? portsInfo.ports : [];
  const visiblePorts = _portFilter === 'exposed' ? allPorts.filter((p) => p.exposure === 'all_interfaces') : allPorts;
  const failed = Array.isArray(net.failed_signins) ? net.failed_signins : [];
  const blockedSet = new Set(blocks.map((b) => String(b.ip || '')));
  const busyTip = t('sechub.busy_tip', 'Applying change…');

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

  const blocksHtml = blocks.length
    ? html`<ul class="sechub-list">
        ${blocks.map((b) => {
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
              class="sechub-btn"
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

  const portsHtml = !portsInfo.supported
    ? html`<p class="sechub-empty">${t('sechub.ports_unsupported', 'Listening port inspection is unavailable on this host.')}</p>`
    : visiblePorts.length
      ? html`<div class="sechub-table-wrap">
          <table class="sechub-table">
            <thead>
              <tr>
                <th>${t('sechub.col_proto', 'Proto')}</th>
                <th>${t('sechub.col_address', 'Address')}</th>
                <th>${t('sechub.col_port', 'Port')}</th>
                <th>${t('sechub.col_process', 'Process')}</th>
                <th>${t('sechub.col_exposure', 'Exposure')}</th>
              </tr>
            </thead>
            <tbody>
              ${visiblePorts.map(
                (p) => html`<tr>
                  <td class="sechub-mono">${String(p.protocol || '').toUpperCase()}</td>
                  <td class="sechub-mono">${p.address || '*'}</td>
                  <td class="sechub-mono">${formatNumber(p.port || 0)}</td>
                  <td>${p.process || '—'}</td>
                  <td>
                    <span class="sechub-pill ${p.exposure === 'all_interfaces' ? 'is-warn' : 'is-muted'}">
                      ${
                        p.exposure === 'all_interfaces'
                          ? t('sechub.exp_all', 'All interfaces')
                          : p.exposure === 'loopback'
                            ? t('sechub.exp_loopback', 'Loopback')
                            : t('sechub.exp_specific', 'Specific IP')
                      }
                    </span>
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
                  class="sechub-btn is-danger"
                  data-sh-quick-block="${ev.actor_ip}"
                  title="${_busy ? busyTip : t('sechub.quick_block_tip', 'Block this IP address for 24 hours')}"
                  ${_busy ? raw('disabled') : raw('')}
                >
                  ${t('sechub.block_ip', 'Block IP')}
                </button>`
                : html`<span class="sechub-pill is-muted">${ev.status || 'failed'}</span>`
            }
          </li>`
        )}
      </ul>`
    : html`<p class="sechub-empty">${t('sechub.no_failed_signins', 'No recent failed sign-in attempts.')}</p>`;

  return html`
    <section class="sechub-card" aria-label="${t('sechub.fw_title', 'Host Firewall')}">
      <div class="sechub-card-head">
        <div>
          <h3 class="sechub-card-title">${t('sechub.fw_title', 'Host Firewall')}</h3>
          <p class="sechub-card-sub">
            ${
              fw.possible
                ? t('sechub.fw_desc', 'Allows your home network while restricting outside access to selected services.')
                : fwUnavailableMsg
            }
          </p>
        </div>
        <span class="sechub-pill ${fw.enabled ? 'is-ok' : 'is-muted'}">
          ${fw.enabled ? t('sechub.state_on', 'On') : t('sechub.state_off', 'Off')}
        </span>
      </div>

      ${
        fw.trial
          ? html`<div class="sechub-banner is-warn">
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
    </section>

    <section class="sechub-card" aria-label="${t('sechub.blocks_title', 'Blocked IP Addresses')}">
      <div class="sechub-card-head">
        <h3 class="sechub-card-title">${t('sechub.blocks_title', 'Blocked IP Addresses')}</h3>
        <span class="sechub-pill ${blocks.length ? 'is-warn' : 'is-ok'}">${blocksCountText}</span>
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
            <option value="24" ${_blockHours === '24' ? raw('selected') : raw('')}>${t('sechub.dur_24h', '24 hours')}</option>
            <option value="168" ${_blockHours === '168' ? raw('selected') : raw('')}>${t('sechub.dur_7d', '7 days')}</option>
            <option value="" ${_blockHours === '' ? raw('selected') : raw('')}>${t('sechub.permanent', 'Permanent')}</option>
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
      ${blocksHtml}
    </section>

    <section class="sechub-card" aria-label="${t('sechub.ports_title', 'Listening Ports')}">
      <div class="sechub-card-head">
        <h3 class="sechub-card-title">${t('sechub.ports_title', 'Listening Ports')}</h3>
        <div class="sechub-btn-row">
          <span class="sechub-pill is-muted">${portsCountText}</span>
          <span class="sechub-pill ${portsInfo.exposed_count ? 'is-warn' : 'is-ok'}">${exposedCountText}</span>
          <button
            type="button"
            class="sechub-btn ${_portFilter === 'all' ? 'is-primary' : ''}"
            data-sh-port-filter="all"
          >
            ${t('sechub.filter_all', 'All')}
          </button>
          <button
            type="button"
            class="sechub-btn ${_portFilter === 'exposed' ? 'is-primary' : ''}"
            data-sh-port-filter="exposed"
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

  return html`
    <section class="sechub-card" aria-label="${t('sechub.hw_title', 'Hardware Security & Cryptography')}">
      <div class="sechub-card-head">
        <h3 class="sechub-card-title">${t('sechub.hw_title', 'Hardware Security & Cryptography')}</h3>
      </div>

      ${
        sbStatus === 'waiting'
          ? html`<div class="sechub-banner is-warn">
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
        flags.length
          ? html`<div class="sechub-flags" aria-label="${t('sechub.hw_crypto_flags', 'CPU crypto flags')}">
            ${flags.map((f) => html`<span class="sechub-pill is-ok sechub-mono">${f}</span>`)}
          </div>`
          : ''
      }
    </section>

    <section class="sechub-card" aria-label="${t('sechub.ascan_title', 'Container Vulnerability Scanner')}">
      <div class="sechub-card-head">
        <div>
          <h3 class="sechub-card-title">${t('sechub.ascan_title', 'Container Vulnerability Scanner')}</h3>
          <p class="sechub-card-sub">${seriousSummary}</p>
        </div>
        <span class="sechub-pill ${ascan.on ? (serious.length ? 'is-warn' : 'is-ok') : 'is-muted'}">
          ${
            ascan.job
              ? t('sechub.ascan_scanning', 'Scanning…')
              : ascan.on
                ? t('sechub.state_on', 'On')
                : t('sechub.state_off', 'Off')
          }
        </span>
      </div>

      ${ascan.last_error ? html`<div class="sechub-error">${ascan.last_error}</div>` : ''}

      <div class="sechub-kv-grid">
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.ascan_db_updated', 'Database updated')}</span>
          <span class="sechub-kv-val">${fmtWhen(ascan.db_updated_at)}</span>
        </div>
        <div class="sechub-kv">
          <span class="sechub-kv-label">${t('sechub.ascan_apps_tracked', 'Apps checked')}</span>
          <span class="sechub-kv-val">${formatNumber(apps.length)}</span>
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
          ? html`<ul class="sechub-list">
            ${serious.map(
              (a) => html`<li class="sechub-list-item">
                <div class="sechub-item-main">
                  <span class="sechub-item-title">${a.name}</span>
                  <span class="sechub-item-meta">
                    ${t(
                      'sechub.ascan_app_detail',
                      '{count, plural, one {# fixable serious finding} other {# fixable serious findings}}',
                      { count: Number(a.serious || 0) }
                    )}
                  </span>
                </div>
                <span class="sechub-pill ${a.kev ? 'is-crit' : 'is-warn'}">
                  ${a.kev ? t('sechub.ascan_kev', 'Known exploited') : t('sechub.ascan_fixable', 'Fix available')}
                </span>
              </li>`
            )}
          </ul>`
          : ''
      }
    </section>

    <section class="sechub-card" aria-label="${t('sechub.ai_exposure_title', 'AI Runtime Exposure')}">
      <div class="sechub-card-head">
        <h3 class="sechub-card-title">${t('sechub.ai_exposure_title', 'AI Runtime Exposure')}</h3>
        <span class="sechub-pill ${exposedAi.length ? 'is-warn' : 'is-ok'}">
          ${
            exposedAi.length
              ? t('sechub.ai_exposed_count', '{count, plural, one {# exposed} other {# exposed}}', {
                  count: exposedAi.length,
                })
              : t('sechub.state_ok', 'OK')
          }
        </span>
      </div>
      ${
        exposedAi.length
          ? html`<ul class="sechub-list">
            ${exposedAi.map(
              (item) => html`<li class="sechub-list-item">
                <span class="sechub-item-title sechub-mono">${item}</span>
                <span class="sechub-pill is-warn">${t('sechub.exp_all', 'All interfaces')}</span>
              </li>`
            )}
          </ul>`
          : html`<p class="sechub-empty">${t('sechub.ai_none_exposed', 'No AI runtime containers are published on all interfaces.')}</p>`
      }
    </section>
  `;
}

function renderPanel(win) {
  const root = win.querySelector('#sechub-panel-root');
  if (!root) return;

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
}

function renderAll() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  renderHero(win);
  syncTabStrip(win);
  renderPanel(win);
}

async function loadSummary() {
  const seq = ++_loadSeq;
  _loading = true;
  renderAll();
  try {
    const res = await api.get('/api/security-hub/summary');
    if (seq !== _loadSeq || !isOpen()) return;
    _data = res;
    _errorMsg = '';
    KibotoEventBus.emit('security:badge-refresh');
  } catch (err) {
    if (seq !== _loadSeq || !isOpen()) return;
    _errorMsg =
      (/** @type {Error} */ (err) && /** @type {Error} */ (err).message) ||
      t('sechub.load_failed', 'Could not load security summary.');
  } finally {
    if (seq === _loadSeq && isOpen()) {
      _loading = false;
      renderAll();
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

function selectTab(tab) {
  if (!TABS.includes(tab)) return;
  _activeTab = tab;
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  syncTabStrip(win);
  renderPanel(win);
}

function handleAction(action, win) {
  if (action === 'refresh') {
    loadSummary();
    return;
  }
  if (action === 'open-settings') {
    /** @type {any} */ (window).openManagementSection?.('mgmt-pane-security');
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
      { okText: t('sechub.rg_unfreeze', 'Unfreeze writes') }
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
      { okText: t('sechub.rg_turn_off', 'Turn off guard') }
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
      { okText: t('sechub.mw_turn_off', 'Turn off scanner') }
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
      { okText: t('sechub.fw_turn_off', 'Turn off firewall') }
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
      { okText: t('sechub.ascan_turn_off', 'Turn off scan') }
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

    const filterBtn = el.closest('[data-sh-port-filter]')?.getAttribute('data-sh-port-filter');
    if (filterBtn) {
      _portFilter = filterBtn;
      renderPanel(win);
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
        { okText: t('sechub.mw_delete', 'Delete') }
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
        { okText: t('sechub.block_ip', 'Block IP') }
      );
    }
  });

  win.addEventListener('change', (e) => {
    const input = /** @type {HTMLInputElement | null} */ (e.target);
    if (!input) return;
    const kind = input.getAttribute('data-sh-mw-kind');
    if (kind) {
      runAction(() => api.put('/api/security/malware-scan', { [kind]: input.checked }));
    }
  });

  win.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement | HTMLSelectElement | null} */ (e.target);
    if (!el || !el.closest('#sechub-block-form')) return;
    if (el.name === 'ip') _blockIp = el.value;
    if (el.name === 'reason') _blockReason = el.value;
    if (el.name === 'hours') _blockHours = el.value;
  });

  win.addEventListener('submit', (e) => {
    const form = /** @type {HTMLFormElement | null} */ (e.target);
    if (!form || form.id !== 'sechub-block-form') return;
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
      <span>${tabLabel(tab)}</span>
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
        <div class="sechub-hero" id="sechub-hero"></div>
        <div
          class="sechub-tablist"
          id="sechub-tablist"
          role="tablist"
          aria-label="${t('sechub.tabs_aria', 'Security sections')}"
        >
          ${tabButtons}
        </div>
        <div class="sechub-panel-root" id="sechub-panel-root"></div>
      </div>
    </div>`)
  );

  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr);
  wireEvents(win);
  return win;
}

function showWindow() {
  const win = ensureWindow();
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]) d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = closeSecurityApp;
    d.restore?.(DOCK_ID);
  }
  restoreWindowSnap?.(win, DOCK_ID);
  bringToFront?.(win);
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
  await loadSummary();
}

export default { openSecurityApp, closeSecurityApp };
