import { showToast } from './toast.js';
import { eventLook } from './event-level.js';
import { agoText, eventView } from './event-view.js';
import { eventPlace } from './event-view.js';
import { KibotoEventBus } from './event-bus.js';
import { state } from './state.js';
import { DockManager, bringToFront, makeDraggable } from './components/dock.js';
import { toggleWindowMaximize } from './components/dock/snap.js';
import { isCompact } from './device.js';
import { copyText, trapFocus } from './utils.js';
import { applyTranslations, t } from './i18n.js';
import { formatDateTime, formatFixed } from './format.js';
// Metric detail windows (CPU, memory, network…) and the event detail window. Drives have
// their own app, Drive Health (components/drive-health.js).

let activeModalType = null;
let smartOverlay,
  smartCloseBtn,
  smartTitle,
  smartModel,
  smartSerial,
  smartHealth,
  smartHours,
  smartRaw,
  smartLbl1,
  smartLbl2,
  smartLbl3,
  smartLbl4,
  smartRawTitle,
  smartRefreshBtn;
let _unbindSmartTrap = null;
let _eventDetailOverlay = null;
let _unbindEventDetailTrap = null;
let _currentEventDetailData = null;

// The metric window's markup is not in index.html (budgetmv2: first-load room): it is put in the
// page the first time a reading is opened, from src/windows/smart-dialog.html.
let _smartDom = null;

/** Puts the metric window in the page (once) and wires its buttons. */
export function ensureSmartDom() {
  if (document.getElementById('smart-modal-overlay')) {
    bindSmartDialog();
    return Promise.resolve();
  }
  _smartDom ||= import('./windows/smart-dialog.html?raw').then(
    ({ default: markup }) => markup,
    (err) => {
      _smartDom = null;
      throw err;
    }
  );
  return _smartDom.then((markup) => {
    if (!document.getElementById('smart-modal-overlay')) {
      const slot = document.getElementById('smart-modal-slot');
      if (slot) slot.insertAdjacentHTML('beforebegin', markup);
      else document.body.insertAdjacentHTML('beforeend', markup);
      slot?.remove();
      applyTranslations(document.getElementById('smart-modal-overlay') || document);
    }
    bindSmartDialog();
  });
}

function bindBackdropClose(overlay, close) {
  // If a resize loses pointer capture outside the frame, the browser can
  // dispatch the resulting click on the backdrop shared by both targets.
  let startedOnBackdrop = false;
  overlay.addEventListener(
    'pointerdown',
    (e) => {
      startedOnBackdrop = e.target === overlay;
    },
    true
  );
  overlay.addEventListener(
    'pointercancel',
    () => {
      startedOnBackdrop = false;
    },
    true
  );
  overlay.addEventListener('click', (e) => {
    const canClose = startedOnBackdrop || e.detail === 0;
    startedOnBackdrop = false;
    if (e.target === overlay && canClose) close();
  });
}

function bindSmartDialog() {
  const overlay = document.getElementById('smart-modal-overlay');
  if (!overlay || overlay.dataset.bound) return;
  overlay.dataset.bound = '1';
  smartOverlay = overlay;
  smartCloseBtn = document.getElementById('smart-modal-close');
  smartTitle = document.getElementById('smart-modal-title');
  smartModel = document.getElementById('smart-meta-model');
  smartSerial = document.getElementById('smart-meta-serial');
  smartHealth = document.getElementById('smart-meta-health');
  smartHours = document.getElementById('smart-meta-hours');
  smartRaw = document.getElementById('smart-raw-output');
  smartLbl1 = document.getElementById('smart-lbl-1');
  smartLbl2 = document.getElementById('smart-lbl-2');
  smartLbl3 = document.getElementById('smart-lbl-3');
  smartLbl4 = document.getElementById('smart-lbl-4');
  smartRawTitle = document.getElementById('smart-modal-raw-title');
  smartRefreshBtn = document.getElementById('smart-modal-refresh');
  const minBtn = document.getElementById('smart-min') || document.getElementById('smart-modal-min');

  if (smartRefreshBtn) {
    smartRefreshBtn.addEventListener('click', () => {
      if (activeModalType) {
        openMetricModal(activeModalType);
      }
    });
  }
  if (smartCloseBtn) {
    const handleClose = (e) => {
      if (e && e.type === 'touchend') {
        e.preventDefault();
        e.stopPropagation();
      }
      closeSmartModal();
    };
    smartCloseBtn.addEventListener('click', handleClose);
    smartCloseBtn.addEventListener('touchend', handleClose);
  }
  if (minBtn) {
    const handleMin = (e) => {
      if (e && e.type === 'touchend') {
        e.preventDefault();
        e.stopPropagation();
      }
      if (DockManager) DockManager.minimize('diagnostics');
    };
    minBtn.addEventListener('click', handleMin);
    minBtn.addEventListener('touchend', handleMin);
  }
  bindBackdropClose(overlay, closeSmartModal);
  const modalWin = smartOverlay.querySelector('.smart-modal-window');
  if (modalWin) {
    makeDraggable(modalWin, smartOverlay.querySelector('.smart-modal-header'), 'smart');
    overlay.querySelector('#smart-modal-max')?.addEventListener('click', () => {
      if (!isCompact()) toggleWindowMaximize(modalWin, 'smart');
    });
  }
}

let _eventDetailDom = null;

function bindEventDetailDialog() {
  const overlay = document.getElementById('event-detail-modal-overlay');
  if (!overlay) return;
  _eventDetailOverlay = overlay;
  if (overlay.dataset.kbEventDetailBound) return;
  overlay.dataset.kbEventDetailBound = '1';

  const eventDetailClose = document.getElementById('event-detail-close');
  const eventDetailCloseBtn = document.getElementById('event-detail-close-btn');
  const eventDetailCopyBtn = document.getElementById('event-detail-copy-btn');
  const eventDetailHeader = document.getElementById('event-detail-header');
  const eventDetailWindow = overlay.querySelector('.smart-modal-window');

  if (eventDetailClose) eventDetailClose.addEventListener('click', closeEventDetailModal);
  if (eventDetailCloseBtn) eventDetailCloseBtn.addEventListener('click', closeEventDetailModal);
  bindBackdropClose(overlay, closeEventDetailModal);

  if (eventDetailWindow && eventDetailHeader && makeDraggable) {
    makeDraggable(eventDetailWindow, eventDetailHeader, 'event-detail');
  }

  if (eventDetailCopyBtn) {
    eventDetailCopyBtn.addEventListener('click', async () => {
      if (!_currentEventDetailData) return;
      let textToCopy = JSON.stringify(_currentEventDetailData, null, 2);
      if (_currentEventDetailData?.details?.report_markdown) {
        textToCopy = _currentEventDetailData.details.report_markdown;
      }
      try {
        await copyText(textToCopy);
        const copyLabel = document.getElementById('event-detail-copy-text');
        const copyIcon = document.getElementById('event-detail-copy-icon');
        if (copyLabel) copyLabel.textContent = t('event_detail.copied', 'Copied!');
        if (copyIcon) copyIcon.textContent = '✓';
        eventDetailCopyBtn.style.borderColor = 'var(--ok2, #10b981)';
        eventDetailCopyBtn.style.color = 'var(--ok2, #10b981)';
        showToast(t('toast.event_details_copied_to_clipboard', 'Event details copied to clipboard'), 'info');
        setTimeout(() => {
          if (copyLabel) copyLabel.textContent = t('event_detail.copy', 'Copy details');
          if (copyIcon) copyIcon.textContent = '📋';
          eventDetailCopyBtn.style.borderColor = 'var(--kb-stroke-4, rgba(255, 255, 255, 0.14))';
          eventDetailCopyBtn.style.color = 'var(--role-n11, #fff)';
        }, 2000);
      } catch (err) {
        console.warn('Copy details failed:', err);
      }
    });
  }
}

export function ensureEventDetailDom() {
  if (document.getElementById('event-detail-modal-overlay')) {
    bindEventDetailDialog();
    return Promise.resolve();
  }
  _eventDetailDom ||= import('./windows/event-detail.html?raw').then(
    ({ default: markup }) => markup,
    (err) => {
      _eventDetailDom = null;
      throw err;
    }
  );
  return _eventDetailDom.then((markup) => {
    if (!document.getElementById('event-detail-modal-overlay')) {
      const slot = document.getElementById('event-detail-slot');
      if (slot) slot.insertAdjacentHTML('beforebegin', markup);
      else document.body.insertAdjacentHTML('beforeend', markup);
      slot?.remove();
      applyTranslations(document.getElementById('event-detail-modal-overlay') || document);
    }
    bindEventDetailDialog();
  });
}

export function initModals() {
  bindSmartDialog();
  bindEventDetailDialog();
}

if (document.readyState === 'loading') {
  window.addEventListener('DOMContentLoaded', initModals);
} else {
  initModals();
}

let _smartFetchController = null;

function updateMetricModalLive() {
  const s = _latestStats || state.latestStats;
  if (!smartOverlay || !smartOverlay.classList.contains('open') || !s || !activeModalType) return;

  if (activeModalType === 'storage') {
    smartModel.textContent = s.storage.used;
    smartSerial.textContent = s.storage.total;
    smartHealth.textContent = `${s.storage.pct}%`;
    smartHealth.style.color = s.storage.pct >= 90 ? 'var(--crit)' : 'var(--ok)';
    smartRaw.textContent = JSON.stringify(s.disks, null, 2);
  } else if (activeModalType === 'cpu') {
    smartModel.textContent = `${s.cpu.temp}°C`;
    smartSerial.textContent = `${s.cpu.util}%`;
    smartHealth.textContent = s.cpu.temp >= 75 ? t('modal.heat_high', 'High') : t('modal.heat_ok', 'Normal');
    smartHealth.style.color = s.cpu.temp >= 75 ? 'var(--warn)' : 'var(--ok)';
    smartHours.textContent = s.uptime;
    smartRaw.textContent = t(
      'modal.raw_cpu',
      'Host: {name}\nIP: {ip}\nTemperature: {temp}°C\nBusy: {util}%\nRunning for: {uptime}',
      { name: s.name, ip: s.ip, temp: s.cpu.temp, util: s.cpu.util, uptime: s.uptime }
    );
  } else if (activeModalType === 'mem') {
    smartModel.textContent = `${s.mem.used_gb} GB`;
    smartSerial.textContent = `${s.mem.total_gb} GB`;
    smartHealth.textContent = `${s.mem.pct}%`;
    smartHealth.style.color = s.mem.pct >= 90 ? 'var(--crit)' : 'var(--ok)';
    smartHours.textContent = `${formatFixed(s.mem.total_gb - s.mem.used_gb, 1)} GB`;
    smartRaw.textContent = JSON.stringify(s.mem, null, 2);
  } else if (activeModalType === 'fans') {
    const f = s.fans || [];
    smartModel.textContent = f[0] ? `${f[0]} RPM` : 'N/A';
    smartSerial.textContent = f[1] ? `${f[1]} RPM` : 'N/A';
    smartHealth.textContent = f[2] ? `${f[2]} RPM` : 'N/A';
    smartRaw.textContent = t(
      'modal.raw_fans',
      'Fan 1 (disks): {f1} RPM\nFan 2 (disks): {f2} RPM\nFan 3 (processor): {f3} RPM\nSensors: /sys/class/hwmon\nDuty range: 0–183',
      { f1: f[0] || 0, f2: f[1] || 0, f3: f[2] || 0 }
    );
  } else if (activeModalType === 'net') {
    const idle = t('modal.no_traffic', '0 KB/s');
    smartModel.textContent = s.net ? s.net.tx : idle;
    smartSerial.textContent = s.net ? s.net.rx : idle;
    smartHealth.textContent = t('modal.link_up', 'Connected');
    smartHealth.style.color = 'var(--ok)';
    smartHours.textContent = s.ip;
    smartRaw.textContent = t('modal.raw_net', 'Address: {ip}\nSending: {tx}\nReceiving: {rx}\nSource: /proc/net/dev', {
      ip: s.ip,
      tx: s.net ? s.net.tx : idle,
      rx: s.net ? s.net.rx : idle,
    });
  }
}

export function openMetricModal(type) {
  const s = _latestStats || state.latestStats;
  if (!s) return;
  if (!document.getElementById('smart-modal-overlay')) {
    ensureSmartDom()
      .then(() => openMetricModal(type))
      .catch((err) => console.warn('The reading window did not load:', err));
    return;
  }
  bindSmartDialog();
  if (!smartOverlay) return;
  activeModalType = type;
  smartOverlay.style.display = 'flex';
  smartOverlay.classList.remove('window-minimized');
  smartOverlay.classList.add('open');
  if (DockManager) {
    // its own dock id: Drive Health is 'drive-health' (a pin stored as 'smart' is Drive Health)
    DockManager.register('diagnostics', smartOverlay, '#i-disk', 'Diagnostics');
    DockManager.restore('diagnostics');
  }
  const modalWin = smartOverlay.querySelector('.smart-modal-window');
  if (modalWin && bringToFront) bringToFront(modalWin);
  if (_unbindSmartTrap) {
    _unbindSmartTrap();
  }
  if (modalWin) _unbindSmartTrap = trapFocus(modalWin, closeSmartModal);

  const actionsBox = document.getElementById('smart-actions-container');
  if (actionsBox) actionsBox.style.display = 'none';

  const navTabs = document.getElementById('smart-nav-tabs');
  if (navTabs) navTabs.style.display = 'none';
  const healthPane = document.getElementById('smart-pane-health');
  const selftestPane = document.getElementById('smart-pane-selftest');
  const rawPane = document.getElementById('smart-pane-raw');
  if (healthPane) {
    healthPane.classList.add('active');
    healthPane.style.display = 'block';
  }
  if (selftestPane) {
    selftestPane.classList.remove('active');
    selftestPane.style.display = 'none';
  }
  if (rawPane) {
    rawPane.classList.add('active');
    rawPane.style.display = 'block';
  }
  const rawFilterWrap = document.querySelector('.smart-raw-toolbar');
  if (rawFilterWrap) rawFilterWrap.style.display = 'none';

  if (type === 'storage') {
    smartTitle.innerHTML = `<svg class="ic"><use href="#i-disk"/></svg> ${t('modal.storage_diag', 'Storage array diagnostics')}`;
    smartLbl1.textContent = t('modal.used_space', 'Used');
    smartLbl2.textContent = t('modal.total_cap', 'Total');
    smartLbl3.textContent = t('modal.utilization', 'In use');
    smartLbl4.textContent = t('modal.target_pool', 'Pool');
    smartHours.textContent = '/mnt/user';
    if (smartRawTitle) smartRawTitle.textContent = t('modal.raw_title_storage', 'Disks in use');
  } else if (type === 'cpu') {
    smartTitle.innerHTML = `<svg class="ic"><use href="#i-cpu"/></svg> ${t('modal.cpu_diag', 'Processor diagnostics')}`;
    smartLbl1.textContent = t('modal.core_temp', 'Temperature');
    smartLbl2.textContent = t('modal.active_util', 'Busy');
    smartLbl3.textContent = t('modal.thermal_state', 'Heat');
    smartLbl4.textContent = t('modal.system_uptime', 'Running for');
    if (smartRawTitle) smartRawTitle.textContent = t('modal.raw_title_cpu', 'Processor details');
  } else if (type === 'mem') {
    smartTitle.innerHTML = `<svg class="ic"><use href="#i-mem"/></svg> ${t('modal.mem_diag', 'Memory distribution')}`;
    smartLbl1.textContent = t('modal.ram_used', 'Memory used');
    smartLbl2.textContent = t('modal.ram_total', 'Memory total');
    smartLbl3.textContent = t('modal.usage', 'Usage');
    smartLbl4.textContent = t('modal.free_mem', 'Free memory');
    if (smartRawTitle) smartRawTitle.textContent = t('modal.raw_title_mem', 'Memory details');
  } else if (type === 'fans') {
    smartTitle.innerHTML = `<svg class="ic"><use href="#i-fan"/></svg> ${t('modal.fans_diag', 'Cooling & fan tachometers')}`;
    smartLbl1.textContent = t('modal.rear_fan_1', 'Rear fan 1');
    smartLbl2.textContent = t('modal.rear_fan_2', 'Rear fan 2');
    smartLbl3.textContent = t('modal.cpu_fan', 'Processor fan');
    smartHealth.style.color = 'var(--ok2)';
    smartLbl4.textContent = t('modal.hwmon_chip', 'Sensor chip');
    smartHours.textContent = 'zettlab_d8_fans';
    if (smartRawTitle) smartRawTitle.textContent = t('modal.raw_title_fans', 'Fan sensors');
  } else if (type === 'net') {
    smartTitle.innerHTML = `<svg class="ic"><use href="#i-net"/></svg> ${t('modal.net_diag', 'Network throughput diagnostics')}`;
    smartLbl1.textContent = t('modal.current_tx', 'Sending now');
    smartLbl2.textContent = t('modal.current_rx', 'Receiving now');
    smartLbl3.textContent = t('modal.link_state', 'Connection');
    smartLbl4.textContent = t('modal.primary_ip', 'IP address');
    if (smartRawTitle) smartRawTitle.textContent = t('modal.raw_title_net', 'Network interface');
  }
  updateMetricModalLive();
}

export function closeSmartModal() {
  activeModalType = null;
  if (_smartFetchController) {
    _smartFetchController.abort();
    _smartFetchController = null;
  }
  if (_unbindSmartTrap) {
    _unbindSmartTrap();
    _unbindSmartTrap = null;
  }
  if (smartOverlay) {
    smartOverlay.classList.remove('open');
    smartOverlay.style.display = 'none';
  }
  if (DockManager) DockManager.unregister('diagnostics');
}

// --- EVENT BUS BINDINGS ---
let _latestStats = null;
KibotoEventBus.addEventListener('stats_tick', (e) => {
  _latestStats = /** @type {CustomEvent} */ (e).detail;
  if (typeof updateMetricModalLive === 'function') {
    updateMetricModalLive();
  }
});

KibotoEventBus.addEventListener('modal:metric:open', (e) => {
  openMetricModal(/** @type {CustomEvent} */ (e).detail);
});

KibotoEventBus.addEventListener('modal:smart:close', () => closeSmartModal());

export function closeEventDetailModal() {
  if (_unbindEventDetailTrap) {
    _unbindEventDetailTrap();
    _unbindEventDetailTrap = null;
  }
  if (!_eventDetailOverlay || !document.body.contains(_eventDetailOverlay)) {
    _eventDetailOverlay = document.getElementById('event-detail-modal-overlay');
  }
  if (_eventDetailOverlay) {
    _eventDetailOverlay.classList.remove('open');
    _eventDetailOverlay.style.display = 'none';
  }
}

export function openEventDetailModal(ev) {
  if (!ev) return;
  _currentEventDetailData = ev;
  if (!_eventDetailOverlay || !document.body.contains(_eventDetailOverlay)) {
    _eventDetailOverlay = document.getElementById('event-detail-modal-overlay');
  }
  if (!_eventDetailOverlay) {
    ensureEventDetailDom()
      .then(() => openEventDetailModal(ev))
      .catch(() => {});
    return;
  }
  bindEventDetailDialog();

  _eventDetailOverlay.style.display = 'flex';
  _eventDetailOverlay.classList.remove('window-minimized');
  _eventDetailOverlay.classList.add('open');

  const modalWin = _eventDetailOverlay.querySelector('.smart-modal-window');
  if (modalWin && bringToFront) bringToFront(modalWin);
  if (_unbindEventDetailTrap) {
    _unbindEventDetailTrap();
  }
  if (modalWin) _unbindEventDetailTrap = trapFocus(modalWin, closeEventDetailModal);

  const headerIcon = document.getElementById('event-detail-header-icon');
  const badgeIcon = document.getElementById('event-detail-badge-icon');
  const badgeText = document.getElementById('event-detail-badge-text');
  const badgeEl = document.getElementById('event-detail-badge');
  const subsystemEl = document.getElementById('event-detail-subsystem');
  const relTimeEl = document.getElementById('event-detail-reltime');
  const headlineEl = document.getElementById('event-detail-event-title');
  const messageEl = document.getElementById('event-detail-event-message');
  const localTimeEl = document.getElementById('event-detail-localtime');
  const epochEl = document.getElementById('event-detail-epoch');
  const rawEl = document.getElementById('event-detail-raw');
  const contextBtn = document.getElementById('event-detail-context-btn');

  const lvl = eventLook(ev.level);
  const view = eventView(ev); // the reader's language: the dialog showed the server's English
  let icon = 'ℹ️';
  let badgeColor = 'var(--role-primary-text, #4fd8c4)';
  let badgeBg = 'rgba(51, 205, 184, 0.2)';
  let badgeBorder = 'rgba(51, 205, 184, 0.4)';

  if (lvl === 'error') {
    icon = '❌';
    badgeColor = 'var(--crit, #ff5c5c)';
    badgeBg = 'rgba(239, 68, 68, 0.2)';
    badgeBorder = 'rgba(239, 68, 68, 0.4)';
  } else if (lvl === 'warning') {
    icon = '⚠️';
    badgeColor = 'var(--warn, #f5a623)';
    badgeBg = 'rgba(245, 166, 35, 0.2)';
    badgeBorder = 'rgba(245, 166, 35, 0.4)';
  } else if (lvl === 'success') {
    icon = '✅';
    badgeColor = 'var(--ok2, #10b981)';
    badgeBg = 'rgba(16, 185, 129, 0.2)';
    badgeBorder = 'rgba(16, 185, 129, 0.4)';
  }

  if (headerIcon) headerIcon.textContent = icon;
  if (badgeIcon) badgeIcon.textContent = icon;
  if (badgeText) badgeText.textContent = view.word;
  if (badgeEl) {
    badgeEl.style.color = badgeColor;
    badgeEl.style.background = badgeBg;
    badgeEl.style.border = `1px solid ${badgeBorder}`;
  }

  // The page that deals with the entry comes from the entry itself (SET-13). It was guessed from
  // English words in the text, the first of fourteen patterns winning: a failed backup that
  // "could not copy" was filed under the card slots.
  const place = eventPlace(ev);
  const actionLabel = place.label;
  const actionFn = () => {
    closeEventDetailModal();
    place.open();
  };
  if (subsystemEl) subsystemEl.textContent = place.name;

  const ts = ev.ts || Math.floor(Date.now() / 1000);
  const now = Math.floor(Date.now() / 1000);
  const relText = [agoText(ts, now), view.repeated].filter(Boolean).join(' · ');

  const dt = new Date(ts * 1000);
  if (relTimeEl) relTimeEl.textContent = relText;
  if (localTimeEl) localTimeEl.textContent = formatDateTime(dt);
  if (epochEl) epochEl.textContent = `${ts} (${dt.toISOString()})`;

  if (headlineEl) headlineEl.textContent = view.title || t('mdx.notification', 'System notification');
  if (messageEl) messageEl.textContent = view.message || '--';

  if (rawEl) {
    if (ev.details && ev.details.report_markdown) {
      rawEl.textContent = ev.details.report_markdown;
    } else {
      try {
        rawEl.textContent = JSON.stringify(ev, null, 2);
      } catch {
        rawEl.textContent = String(ev);
      }
    }
  }

  if (contextBtn) {
    if (actionLabel && actionFn) {
      contextBtn.textContent = actionLabel;
      contextBtn.style.display = 'inline-block';
      contextBtn.onclick = actionFn;
    } else {
      contextBtn.style.display = 'none';
      contextBtn.onclick = null;
    }
  }
}

window.openEventDetailModal = openEventDetailModal;
window.closeEventDetailModal = closeEventDetailModal;

KibotoEventBus.addEventListener('modal:event-detail:open', (e) => {
  openEventDetailModal(/** @type {CustomEvent} */ (e).detail);
});

KibotoEventBus.addEventListener('modal:event-detail:close', () => closeEventDetailModal());

window.addEventListener('kiboto:lang-changed', () => {
  if (_eventDetailOverlay && _eventDetailOverlay.classList.contains('open') && _currentEventDetailData) {
    openEventDetailModal(_currentEventDetailData);
  }
  if (!smartOverlay || !smartOverlay.classList.contains('open') || !activeModalType) return;
  openMetricModal(activeModalType);
});

window.closeSmartModal = closeSmartModal;
