/**
 * Mission Control: UPS telemetry, events and the UPS settings drawer.
 * Split out of management.js (ARCH-1); management.js re-exports everything here.
 */
import { serverSaid } from '../../server-text.js';
import { api } from '../../api.js';
import { showToast, showConfirmToast } from '../../toast.js';
import { escapeHtml, scrollMotion } from '../../utils.js';
import { t } from '../../i18n.js';
import { formatDateTime } from '../../format.js';
import { setIconLabel } from '../../ui/primitives.js';
import { renderPowerTop, livePowerSummary, updatePowerStatus, shutdownWarning } from './power-top.js';
import { renderPowerHistory } from './power-history.js';
import { renderPowerCheck } from './power-check.js';
import { renderPowerSwitch } from './power-switch.js';
import { isAdministrator } from '../../admin-only.js';
import { upsReading, upsPresentation, observeUpsReading, upsDescription } from '../../ups-reading.js';

/** The UPS's state in words (sweep, 18 Nov: "ONLINE" stayed English in every language). */
export function upsStateWord(ups, permissionError = false) {
  const u = ups || {};
  if (permissionError) return t('upx.perm', 'Permission required');
  const read = upsReading(u);
  if (read === 'none') return t('upx.offline', 'Offline');
  if (read === 'unreadable' || read === 'unreachable') return t('upx.no_reading', 'No reading');
  return upsPresentation(u).label;
}

const COLORS = { ok: 'var(--ok2)', warn: 'var(--warn)', crit: 'var(--crit)', muted: 'var(--muted)' };

// A pending fetch belongs to this window. A later stats event wins over an earlier request.
const samples = new WeakMap();
const policies = new WeakMap();
const checkedAt = new WeakMap();
let request = 0;

// Ask the server at transitions and policy boundaries. The server alone decides whether a
// shutdown is underway. A slow retry also covers timers whose start wasn't known on entry.
export function needsPowerRefresh(previous, ups, policy, lastCheck, now) {
  const before = upsPresentation(previous);
  const view = upsPresentation(ups);
  // The UPS's low flag can arrive after the gauge already crossed its visual threshold.
  if (before.source !== view.source || before.low !== view.low || before.flaggedLow !== view.flaggedLow) return true;
  if (['shutting', 'by_hand'].includes(policy?.state)) return now - lastCheck >= 30000;
  if (view.source !== 'battery') return false;
  const rule = policy?.rule;
  const crossed = (a, b, limit) => b != null && b <= limit && (a == null || a > limit);
  if (
    crossed(before.charge, view.charge, rule?.battery_pct) ||
    crossed(previous?.time_left_min, ups.time_left_min, rule?.minutes)
  )
    return true;
  const timed = rule?.policy === 'timer' || (view.charge == null && ups.time_left_min == null);
  const due = (policy?.since + rule?.timer_sec) * 1000;
  return (timed && lastCheck < due && now >= due) || now - lastCheck >= 30000;
}

export function renderUpsTelemetry(ups) {
  if (!ups) return;
  observeUpsReading(ups);
  const view = upsPresentation(ups);
  const onBattery = view.source === 'battery';
  const known = onBattery || view.source === 'mains';
  const box = document.getElementById('ups-status-line');
  if (box) {
    const previous = samples.get(box);
    samples.set(box, ups);
    const policy = policies.get(box);
    if (policies.has(box)) {
      const summary = livePowerSummary(ups, policy);
      updatePowerStatus(box, summary);
      const pane = document.getElementById('mgmt-sec-ups');
      if (pane) {
        pane.dataset.upsState = box.dataset.state;
        pane.dataset.power = summary.state;
      }
    }
    // A low-battery flag can arrive while the first policy is still in flight.
    if (checkedAt.has(box) && needsPowerRefresh(previous, ups, policy, checkedAt.get(box), Date.now())) {
      void renderPowerSummary(ups, ++request);
    }
  }
  // Drop cached measurements together when communication is lost.
  if (!known)
    ups = {
      available: false,
      permission_error: ups.permission_error,
      permission_detail: ups.permission_detail,
      unreachable: ups.unreachable,
      unreadable: view.source === 'unreadable',
      status: ups.status,
      model: ups.model,
      protocol: ups.protocol,
    };
  const isPermErr = Boolean(ups.permission_error);
  // an icon for the state beside the figure, and the state in words for a screen reader and on
  // hover: "on battery" was a colour only (SET-15, Power B10)
  const state = upsState(ups);
  const icon = { cut: '⚡ ', look: '⚠ ', unreadable: '! ' }[state] || '';
  const upsVal = isPermErr
    ? t('upx.perm_short', 'Perm req')
    : ups.battery_charge_pct != null
      ? `${icon}${ups.battery_charge_pct}%`
      : state === 'unreadable'
        ? t('upx.no_reading', 'No reading')
        : ups.available
          ? t('upx.active', 'Active')
          : t('upx.no_ups_short', 'No UPS');
  const upsWords = upsSentence(ups);
  const upsPill = document.getElementById('mgmt-hub-ups-pill');
  if (upsPill) {
    upsPill.title = upsWords;
    upsPill.setAttribute('aria-label', upsWords);
    upsPill.textContent = upsVal;
    upsPill.style.color = isPermErr ? COLORS.crit : COLORS[view.tone];
  }
  // the sidebar's Power mark is plain (setcv-a): a 1 when the UPS needs a look (on battery, low,
  // or unreadable), nothing when all is well; the sentence says which on hover and to a screen reader
  const sideUpsBadge = document.getElementById('mgmt-sidebar-ups-badge');
  if (sideUpsBadge) {
    const look = ['cut', 'look', 'unreadable'].includes(state);
    sideUpsBadge.textContent = '1';
    sideUpsBadge.title = upsWords;
    sideUpsBadge.setAttribute('aria-label', upsWords);
    sideUpsBadge.classList.add('is-look');
    sideUpsBadge.style.display = look ? 'inline-block' : 'none';
  }

  const statusEl = document.getElementById('mgmt-ups-status');
  const modelEl = document.getElementById('mgmt-ups-model');
  const chargeEl = document.getElementById('mgmt-ups-charge');
  const runtimeEl = document.getElementById('mgmt-ups-runtime');
  const loadEl = document.getElementById('mgmt-ups-load');
  const linevEl = document.getElementById('mgmt-ups-linev');
  const protocolEl = document.getElementById('mgmt-ups-protocol');
  const battvEl = document.getElementById('mgmt-ups-battv');
  const batteryState = document.getElementById('ups-battery-state');

  if (statusEl) {
    statusEl.textContent = upsStateWord(ups, isPermErr);
    statusEl.title = ups.status || ''; // the UPS's own word (ONLINE, OB DISCHRG) for whoever knows it
    statusEl.style.color = isPermErr ? 'var(--err, #eb5757)' : COLORS[view.tone];
  }
  if (modelEl) modelEl.textContent = ups.model || '—';
  if (chargeEl) {
    chargeEl.textContent = view.charge != null ? `${Math.round(view.charge)}%` : '—';
    chargeEl.style.color = view.charge == null ? COLORS.muted : COLORS[view.tone];
  }
  if (batteryState) {
    batteryState.textContent =
      view.state === 'battery'
        ? ups.battery_state === 'discharging'
          ? t('upx.discharging', 'Discharging')
          : t('mgmt.ups_twin_battery', 'Battery')
        : view.state !== 'mains'
          ? view.label
          : view.charge === 100
            ? t('upx.full', 'Fully charged')
            : ups.battery_state === 'idle'
              ? t('upx.idle', 'Not charging')
              : t('mgmt.ups_twin_battery', 'Battery');
    batteryState.style.color = COLORS[view.tone];
  }
  if (runtimeEl)
    runtimeEl.textContent =
      ups.time_left_min != null
        ? t('upx.backup_time', 'About {min} min on battery', { min: Math.round(ups.time_left_min) })
        : '';
  if (linevEl) linevEl.textContent = ups.line_volts != null ? `${ups.line_volts} V` : '—';
  if (protocolEl) {
    protocolEl.textContent = ups.protocol === 'direct_usb_hid' ? 'USB/HID' : (ups.protocol || '—').replaceAll('_', ' ');
    const currentUpsMode = document.querySelector('input[name="ups-mode"]:checked')?.value || 'auto';
    updateUpsConnCardState(currentUpsMode, ups);
  }
  if (battvEl) battvEl.textContent = ups.battery_volts != null ? `${ups.battery_volts} V` : '—';

  // Digital Twin Nodes
  const flowContainer = document.getElementById('ups-power-flow-container');
  const twinLinev = document.getElementById('ups-twin-linev');
  const twinGridStatus = document.getElementById('ups-twin-grid-status');
  const twinWatts = document.getElementById('ups-twin-watts');
  const twinBattVolts = document.getElementById('ups-twin-batt-volts');
  const radialFill = document.getElementById('ups-radial-fill');
  const gridDot = document.getElementById('ups-grid-dot');
  const emergencyBanner = document.getElementById('ups-emergency-banner');
  const emergencyCountdown = document.getElementById('ups-emergency-countdown');
  const permBanner = document.getElementById('ups-permission-banner');
  const permMsg = document.getElementById('ups-permission-msg');

  if (permBanner) {
    if (isPermErr) {
      permBanner.style.display = 'flex';
      if (permMsg && ups.permission_detail) {
        permMsg.textContent = ups.permission_detail;
      }
    } else {
      permBanner.style.display = 'none';
    }
  }

  if (twinLinev)
    twinLinev.textContent = onBattery
      ? t('upx.state_battery', 'On battery')
      : known
        ? t('upx.state_mains', 'On mains power')
        : t('upx.no_reading', 'No reading');
  if (twinGridStatus)
    twinGridStatus.textContent = [
      ups.line_volts != null ? `${ups.line_volts} V` : '',
      ups.line_freq_hz != null ? `${ups.line_freq_hz} Hz` : '',
    ]
      .filter(Boolean)
      .join(' · ');
  const watts = ups.power_watts;
  const load = ups.load_pct != null ? t('upx.load_pct', '{pct} % load', { pct: ups.load_pct }) : '';
  if (twinWatts)
    twinWatts.textContent = watts != null ? `${ups.power_watts_estimated ? '≈ ' : ''}${watts} W` : load || '—';
  if (loadEl) loadEl.textContent = watts != null ? load : '';
  if (twinBattVolts)
    twinBattVolts.textContent = [
      ups.battery_volts != null ? `${ups.battery_volts} V` : '',
      ups.battery_temp_c != null ? `${ups.battery_temp_c}°C` : '',
    ]
      .filter(Boolean)
      .join(' · ');

  // Radial progress ring (circumference for r=28 is 175.93)
  if (radialFill) {
    // an unknown charge is an empty, grey ring, not a full green one (SET-15, B5)
    radialFill.style.strokeDashoffset = String(175.93 * (1 - (view.charge ?? 0) / 100));
    radialFill.style.stroke = view.charge == null ? COLORS.muted : COLORS[view.tone];
  }
  if (flowContainer) {
    flowContainer.classList.toggle('on-battery', onBattery);
    flowContainer.classList.toggle('critical-battery', Boolean(view.low));
  }
  if (gridDot) gridDot.className = 'ups-card-status-dot ' + (isPermErr || onBattery ? 'danger' : known ? 'active' : '');

  if (emergencyBanner) {
    if (onBattery) {
      emergencyBanner.style.display = 'flex';
      if (emergencyCountdown) {
        emergencyCountdown.textContent =
          ups.time_left_min != null
            ? t('upx.remaining', '~{min}m remaining', { min: ups.time_left_min })
            : t('upx.on_battery', 'ON BATTERY');
      }
    } else {
      emergencyBanner.style.display = 'none';
    }
  }
}

/** Power history in sentences, the last five first (SET-31, Power stage 3). */
export async function fetchAndRenderUpsEvents() {
  const mount = document.getElementById('ups-history');
  if (!mount) return;
  try {
    const res = await api.get('/api/ups/events');
    renderPowerHistory(mount, res && Array.isArray(res.events) ? res.events : []);
  } catch (err) {
    console.debug('Failed to fetch UPS events:', err);
  }
  import('./power-energy.js').then((m) => m.renderPowerEnergy()).catch(() => {});
}

/** The state in one word: none (no UPS), unreadable, cut (on battery), look (low or replace), mains. */
export function upsState(ups) {
  if (!ups) return 'none';
  const read = upsReading(ups);
  if (read === 'unreachable') return 'unreadable';
  if (read === 'none' || read === 'unreadable') return read;
  if (read === 'battery') return 'cut';
  if (upsPresentation(ups).tone !== 'ok') return 'look';
  return 'mains';
}

/** The sentence for a state, in the reader's language (SET-15, Power 2). */
export function upsSentence(ups) {
  const state = upsState(ups);
  if (state === 'none')
    return t('upx.say_none', 'No battery backup. If the power goes out, this Kiboto goes off at once.');
  if (upsReading(ups) === 'unreachable')
    return t('upx.say_unreachable', 'Kiboto cannot reach your UPS. Check its cable or connection.');
  if (state === 'unreadable') return t('upx.say_unreadable', 'A UPS was found, but Kiboto cannot read it.');
  if (state === 'cut') {
    return ups.time_left_min != null
      ? t('upx.say_cut_min', 'Power cut: this Kiboto runs on its battery, about {min} min left.', {
          min: Math.round(ups.time_left_min),
        })
      : t('upx.say_cut', 'Power cut: this Kiboto runs on its battery.');
  }
  return upsDescription(upsPresentation(ups));
}

/** The first screen from GET /api/power (SET-31, Power stage 3); a bare reading where the server is older. */
async function renderPowerSummary(ups, id) {
  const box = document.getElementById('ups-status-line');
  if (!box) return;
  const initial = samples.get(box) || ups;
  const started = Date.now();
  checkedAt.set(box, started);
  // A transition needs a decision made after it happened, even if an earlier GET is pending.
  const asked = await api.get('/api/power', { dedupe: false }).catch(() => null);
  if (id !== request || document.getElementById('ups-status-line') !== box) return;
  const latest = samples.get(box) || ups;
  const policy = asked?.state
    ? asked
    : ['shutting', 'by_hand'].includes(policies.get(box)?.state)
      ? policies.get(box)
      : null;
  policies.set(box, policy);
  const summary = livePowerSummary(latest, policy);
  const owner = { unraid: 'Unraid', truenas: 'TrueNAS' }[policy?.switch_off?.by];
  const policyEl = document.getElementById('mgmt-ups-policy');
  if (policyEl) policyEl.textContent = policy?.switch_off?.ok ? owner || 'Kiboto' : '—';
  const policyHint = !policy?.switch_off?.ok
    ? shutdownWarning(policy?.switch_off)
    : owner
      ? t('upx.host_policy', '{host} controls shutdown. These limits tell Kiboto when to close apps.', {
          host: owner,
        })
      : '';
  const hint = document.getElementById('ups-host-policy');
  if (hint) {
    hint.hidden = !policyHint;
    hint.textContent = policyHint;
  }
  const intro = document.getElementById('ups-rule-intro');
  if (intro) intro.hidden = Boolean(policyHint);
  renderPowerTop(
    box,
    summary,
    !isAdministrator()
      ? undefined
      : async (byItself) => {
          try {
            await api.post('/api/power/comes-back', { by_itself: byItself });
            showToast(t('pwr.back_saved', 'Thank you. The answer is kept on this page.'), 'success');
          } catch (err) {
            showToast(/** @type {Error} */ (err).message, 'error');
          }
          fetchAndRenderUpsTelemetry();
        }
  );
  renderPowerCheck(document.getElementById('power-check'), summary);
  renderPowerSwitch(document.getElementById('power-switch'));
  const state = box.dataset.state || 'none';
  // no UPS: one sentence and "Set up a UPS"; the gauges, settings and history wait (SET-15, Power B1)
  const pane = document.getElementById('mgmt-sec-ups');
  if (pane) {
    pane.dataset.upsState = state;
    pane.dataset.power = summary.state || 'none'; // "Look again" shows with no UPS, a silent one or one out of reach
  }
  const setup = document.getElementById('ups-show-setup');
  if (setup) {
    setup.hidden = state !== 'none' || Boolean(pane?.classList.contains('ups-show-all'));
    setup.addEventListener('click', () => {
      pane?.classList.add('ups-show-all');
      setup.hidden = true;
      const advanced = /** @type {HTMLDetailsElement | null} */ (document.getElementById('pw-advanced'));
      if (advanced) advanced.open = true; // the connection settings are in Advanced (SET-31)
      document
        .getElementById('ups-cockpit-config-section')
        ?.scrollIntoView?.({ behavior: scrollMotion(), block: 'start' });
    });
  }
  showSetupWhenAdvancedOpens(pane);
  renderPracticeLine(summary.tests?.practice || null);
  _pathBy = summary.switch_off?.by || '';
  applyCutPowerAvailability();

  // The returned rule may be the first time we learn a custom cutoff crossed during the read.
  if (initial !== latest && needsPowerRefresh(initial, latest, policy, started, Date.now())) {
    await renderPowerSummary(latest, id);
  }
}

/**
 * With no UPS, what Advanced holds (the gauges and the connection settings) waits for "Set up a UPS".
 * Opening Advanced by hand is asking for the same: it shows the connection settings, not an empty box.
 * @param {HTMLElement | null} pane
 */
function showSetupWhenAdvancedOpens(pane) {
  const advanced = /** @type {HTMLDetailsElement | null} */ (document.getElementById('pw-advanced'));
  if (!advanced || advanced.dataset.setupWired) return;
  advanced.dataset.setupWired = '1';
  advanced.addEventListener('toggle', () => {
    if (!advanced.open || pane?.dataset.upsState !== 'none') return;
    pane.classList.add('ups-show-all');
    const setup = document.getElementById('ups-show-setup');
    if (setup) setup.hidden = true;
  });
}

let _upsMode = '';
let _pathBy = '';
/** The sockets switch works only when Kiboto itself switches the NAS off over a network UPS (SET-15, Power B7). */
function applyCutPowerAvailability() {
  const chk = /** @type {HTMLInputElement | null} */ (document.getElementById('ups-chk-cutpower'));
  if (!chk) return;
  const can = _pathBy === 'kiboto' && /nut/.test(_upsMode);
  chk.disabled = !can;
  const why = document.getElementById('ups-cutpower-why');
  if (why) why.hidden = can;
}

/** The last practice run and its answer, kept on the page (SET-15, Power B4). */
export function renderPracticeLine(rec) {
  const line = document.getElementById('ups-practice-line');
  if (!line) return;
  if (!rec || !rec.at) {
    line.hidden = true;
    return;
  }
  line.textContent = t('upx.practice_last', 'Last practice run: {when}. {answer}', {
    when: formatDateTime(rec.at * 1000),
    answer: serverSaid(rec, rec.detail || ''),
  });
  line.classList.toggle('is-bad', rec.ok === false);
  line.hidden = false;
}

export async function fetchAndRenderUpsTelemetry() {
  try {
    const id = ++request;
    const box = document.getElementById('ups-status-line');
    const before = samples.get(box);
    const ups = await api.get('/api/ups').catch(() => ({ unreachable: true }));
    if (id !== request || !ups || document.getElementById('ups-status-line') !== box) return;
    if (!box || samples.get(box) === before) renderUpsTelemetry(ups);
    if (id !== request) return;
    await renderPowerSummary(ups, id);
    fetchAndRenderUpsEvents();
  } catch (err) {
    console.debug('Failed to fetch UPS telemetry:', err);
  }
}

export function openUpsDrawer() {
  const drawer = document.getElementById('ups-config-drawer');
  const overlay = document.getElementById('ups-drawer-overlay');
  if (!drawer || !overlay) return;
  drawer.style.display = 'flex';
  overlay.style.display = 'block';
  void drawer.offsetWidth;
  drawer.classList.add('open');
  overlay.classList.add('open');
  loadUpsConfigToDrawer();
  const nut = document.getElementById('nut-server-mount');
  if (nut) import('../nut-server.js').then((m) => m.renderNutServer(nut)); // FEAT-11
}
if (typeof window !== 'undefined') window.openUpsDrawer = openUpsDrawer;

export function closeUpsDrawer() {
  const drawer = document.getElementById('ups-config-drawer');
  const overlay = document.getElementById('ups-drawer-overlay');
  if (!drawer || !overlay) return;
  drawer.classList.remove('open');
  overlay.classList.remove('open');
  setTimeout(() => {
    drawer.style.display = 'none';
    overlay.style.display = 'none';
  }, 250);
}
if (typeof window !== 'undefined') window.closeUpsDrawer = closeUpsDrawer;

let upsSaveDebounceTimer = null;
let isUpsLoadingConfig = false;
let isUpsConfigLoaded = false;

export function setUpsConfigLoaded(val = true) {
  isUpsConfigLoaded = Boolean(val);
}
if (typeof window !== 'undefined') window.setUpsConfigLoaded = setUpsConfigLoaded;

export function updateUpsConnCardState(mode, upsData) {
  const connCard = document.getElementById('ups-drawer-conn-card');
  const badge = document.getElementById('ups-conn-disabled-badge');
  const toggleContainer = document.getElementById('ups-toggle-params-container');
  const toggleBtn = document.getElementById('btn-toggle-ups-conn-params');
  if (!connCard) return;

  const currentMode = mode || document.querySelector('input[name="ups-mode"]:checked')?.value || 'auto';
  const protocolText = (document.getElementById('mgmt-ups-protocol')?.textContent || '').toLowerCase().trim();
  const isUsbProtocol = protocolText.includes('usb') || protocolText.includes('hid');
  const isDirectUsb =
    currentMode === 'usb_hid' ||
    Boolean(upsData?.is_usb) ||
    (upsData?.cable && String(upsData.cable).toLowerCase().includes('usb')) ||
    (upsData?.driver && String(upsData.driver).toLowerCase().includes('usb')) ||
    (currentMode === 'auto' && isUsbProtocol);

  if (isDirectUsb) {
    connCard.classList.add('disabled');
    connCard.setAttribute('aria-disabled', 'true');
    // Hide the connection parameters card when connected via USB or in Direct USB mode
    if (!connCard.dataset.manuallyExpanded) {
      connCard.style.display = 'none';
    } else {
      connCard.style.removeProperty('display');
    }
    if (badge) badge.style.display = 'inline-flex';
    if (toggleContainer) toggleContainer.style.display = 'flex';
    if (toggleBtn) {
      const toggleText = toggleBtn.querySelector('#ups-toggle-params-text');
      if (toggleText) {
        toggleText.textContent = connCard.dataset.manuallyExpanded
          ? t('mgmt.ups_hide_params', 'Hide connection parameters')
          : t('mgmt.ups_show_params', 'Show the connection settings');
      }
    }
  } else {
    delete connCard.dataset.manuallyExpanded;
    connCard.classList.remove('disabled');
    connCard.removeAttribute('aria-disabled');
    connCard.style.removeProperty('display');
    if (badge) badge.style.display = 'none';
    if (toggleContainer) toggleContainer.style.display = 'none';
  }
  const inputs = connCard.querySelectorAll('input, button');
  inputs.forEach((el) => {
    el.disabled = isDirectUsb;
  });
}
if (typeof window !== 'undefined') window.updateUpsConnCardState = updateUpsConnCardState;

export function updateUpsPolicySliders(selectedPolicy) {
  const policy = selectedPolicy || document.querySelector('input[name="ups-policy"]:checked')?.value || 'runtime_left';
  const rtContainer = document.getElementById('ups-slider-runtime-container');
  const battContainer = document.getElementById('ups-slider-battery-container');
  const timerContainer = document.getElementById('ups-slider-timer-container');

  // one rule, the first limit reached wins (Power decision 4): minutes and charge both apply always
  if (rtContainer) rtContainer.style.display = 'flex';
  if (battContainer) battContainer.style.display = 'flex';
  if (timerContainer) timerContainer.style.display = policy === 'timer' ? 'flex' : 'none';

  updateUpsPolicySummary();
}
if (typeof window !== 'undefined') window.updateUpsPolicySliders = updateUpsPolicySliders;

export function updateUpsPolicySummary() {
  const summaryText = document.getElementById('ups-policy-summary-text');
  if (!summaryText) return;

  const policy = document.querySelector('input[name="ups-policy"]:checked')?.value || 'runtime_left';
  const rtVal = /** @type {HTMLInputElement} */ (document.getElementById('ups-slider-runtime'))?.value || 5;
  const battVal = /** @type {HTMLInputElement} */ (document.getElementById('ups-slider-battery'))?.value || 20;
  const timerVal = /** @type {HTMLInputElement} */ (document.getElementById('ups-slider-timer'))?.value || 300;

  let policyDesc = t('pwa.rule_sum', 'At {min} min or {pct} % left, or when the UPS says so', {
    min: rtVal,
    pct: battVal,
  });
  if (policy === 'timer') {
    policyDesc += t('pwa.rule_sum_timer', ', or after {min, plural, one {# minute} other {# minutes}} on battery', {
      min: Math.round(Number(timerVal) / 60),
    });
  }

  summaryText.textContent = t('upx.summary', 'Active: {policy}', { policy: policyDesc });
}
if (typeof window !== 'undefined') window.updateUpsPolicySummary = updateUpsPolicySummary;

export async function saveUpsConfigFromDrawer() {
  if (isUpsLoadingConfig || !isUpsConfigLoaded) {
    console.debug('[UPS] Skipping auto-save: config loading or not yet loaded.');
    return;
  }
  try {
    const mode = document.querySelector('input[name="ups-mode"]:checked')?.value || 'auto';
    const host = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-host'))?.value.trim() || '127.0.0.1';
    let defaultPort = 3551;
    if (mode === 'nut_client') defaultPort = 3493;
    const port =
      parseInt(/** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-port'))?.value, 10) || defaultPort;
    const ups_name = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-name'))?.value.trim() || 'ups';
    const username = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-user'))?.value.trim() || '';
    const passwordRaw = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-pass'))?.value || '';
    const password = passwordRaw.startsWith('••') ? undefined : passwordRaw;

    const policy = document.querySelector('input[name="ups-policy"]:checked')?.value || 'runtime_left';
    const runtime_threshold_min =
      parseInt(/** @type {HTMLInputElement} */ (document.getElementById('ups-slider-runtime'))?.value, 10) || 5;
    const battery_threshold_pct =
      parseInt(/** @type {HTMLInputElement} */ (document.getElementById('ups-slider-battery'))?.value, 10) || 20;
    const shutdown_timer_sec =
      parseInt(/** @type {HTMLInputElement} */ (document.getElementById('ups-slider-timer'))?.value, 10) || 300;

    const container_shutdown_timeout_sec = /** @type {HTMLInputElement} */ (document.getElementById('ups-chk-docker'))
      ?.checked
      ? 45
      : 0;
    const poweroff_ups = Boolean(
      /** @type {HTMLInputElement} */ (document.getElementById('ups-chk-cutpower'))?.checked
    );

    const payload = {
      enabled: true,
      mode,
      host,
      port,
      ups_name,
      username,
      shutdown_policy: policy,
      runtime_threshold_min,
      battery_threshold_pct,
      shutdown_timer_sec,
      container_shutdown_timeout_sec,
      poweroff_ups,
    };
    if (password !== undefined) {
      payload.password = password;
    }

    const statusEl = document.getElementById('ups-save-status');
    if (statusEl) {
      statusEl.textContent = t('ui.saving_2', 'Saving…');
      statusEl.style.display = 'inline-flex';
    }

    await api.post('/api/ups/config', payload);

    if (statusEl) {
      statusEl.textContent = t('mgmt.ups_auto_saved', '✓ Saved');
      statusEl.style.display = 'inline-flex';
      const savedAt = String(Date.now());
      statusEl.dataset.savedAt = savedAt;
      setTimeout(() => {
        if (statusEl && statusEl.dataset.savedAt === savedAt) {
          statusEl.style.display = 'none';
        }
      }, 1500);
    }
    fetchAndRenderUpsTelemetry();
  } catch (err) {
    console.warn('Failed to auto-save UPS configuration:', err);
    const statusEl = document.getElementById('ups-save-status');
    if (statusEl) {
      statusEl.textContent = t('ui.error_2', '✗ Error');
      setTimeout(() => {
        if (statusEl) statusEl.style.display = 'none';
      }, 3000);
    }
  }
}
if (typeof window !== 'undefined') window.saveUpsConfigFromDrawer = saveUpsConfigFromDrawer;

export async function loadUpsConfigToDrawer() {
  try {
    isUpsLoadingConfig = true;
    const cfg = await api.get('/api/ups/config');
    if (!cfg) return;

    // Mode selection
    const mode = cfg.mode || 'auto';
    const modeRadios = document.querySelectorAll('input[name="ups-mode"]');
    modeRadios.forEach((r) => {
      r.checked = r.value === mode;
    });

    // Update connection parameters card state (gray out if Direct USB)
    updateUpsConnCardState(mode);

    // Inputs
    const hostEl = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-host'));
    const portEl = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-port'));
    const nameEl = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-name'));
    const userEl = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-user'));
    const passEl = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-pass'));

    if (hostEl) hostEl.value = cfg.host || '127.0.0.1';
    if (portEl) portEl.value = cfg.port || (mode === 'nut_client' ? 3493 : 3551);
    if (nameEl) nameEl.value = cfg.ups_name || 'ups';
    if (userEl) userEl.value = cfg.username || '';
    if (passEl) passEl.value = cfg.password || '';

    // Shutdown Policy
    const policy = cfg.shutdown_policy || 'runtime_left';
    const policyRadios = document.querySelectorAll('input[name="ups-policy"]');
    policyRadios.forEach((r) => {
      r.checked = r.value === policy;
    });

    // Sliders
    const runtimeSlider = /** @type {HTMLInputElement} */ (document.getElementById('ups-slider-runtime'));
    const runtimeVal = document.getElementById('ups-val-runtime');
    if (runtimeSlider) {
      runtimeSlider.value = cfg.runtime_threshold_min != null ? cfg.runtime_threshold_min : 5;
      if (runtimeVal) runtimeVal.textContent = `${runtimeSlider.value} min`;
    }

    const batterySlider = /** @type {HTMLInputElement} */ (document.getElementById('ups-slider-battery'));
    const batteryVal = document.getElementById('ups-val-battery');
    if (batterySlider) {
      batterySlider.value = cfg.battery_threshold_pct != null ? cfg.battery_threshold_pct : 20;
      if (batteryVal) batteryVal.textContent = `${batterySlider.value} %`;
    }

    const timerSlider = /** @type {HTMLInputElement} */ (document.getElementById('ups-slider-timer'));
    const timerVal = document.getElementById('ups-val-timer');
    if (timerSlider) {
      timerSlider.value = cfg.shutdown_timer_sec != null ? cfg.shutdown_timer_sec : 300;
      if (timerVal) timerVal.textContent = `${timerSlider.value} sec`;
    }

    // Checkboxes
    const chkDocker = /** @type {HTMLInputElement} */ (document.getElementById('ups-chk-docker'));
    if (chkDocker) {
      chkDocker.checked = (cfg.container_shutdown_timeout_sec ?? 45) > 0;
    }

    const chkCutpower = /** @type {HTMLInputElement} */ (document.getElementById('ups-chk-cutpower'));
    if (chkCutpower) {
      chkCutpower.checked = Boolean(cfg.poweroff_ups);
    }
    _upsMode = String(cfg.mode || '');
    applyCutPowerAvailability();

    // Restore policy collapse state
    try {
      const isPolicyCollapsed = localStorage.getItem('kiboto_ups_policy_collapsed') === '1';
      const policyBody = document.getElementById('ups-policy-body');
      const policySummary = document.getElementById('ups-policy-summary');
      const toggleText = document.getElementById('ups-toggle-policy-text');
      if (policyBody && isPolicyCollapsed) {
        policyBody.style.display = 'none';
        if (policySummary) policySummary.style.display = 'flex';
        if (toggleText) toggleText.textContent = t('mgmt.ups_expand_policy', 'Configure policy');
      }
    } catch (_) {}
    updateUpsPolicySliders(policy);

    isUpsConfigLoaded = true;
  } catch (err) {
    console.debug('Failed to load UPS config:', err);
  } finally {
    isUpsLoadingConfig = false;
  }
}

export function initUpsDrawerControls() {
  const loadPromise = loadUpsConfigToDrawer();
  const nut = document.getElementById('nut-server-mount'); // UPS for the other computers, in Advanced (setui-b)
  if (nut) import('../nut-server.js').then((m) => m.renderNutServer(nut)).catch(() => {});
  const btnOpen = document.getElementById('btn-open-ups-config');
  btnOpen?.addEventListener('click', (e) => {
    e.preventDefault();
    const cfgSec = document.getElementById('ups-cockpit-config-section');
    if (cfgSec) {
      cfgSec.scrollIntoView({ behavior: scrollMotion() });
    } else {
      openUpsDrawer();
    }
  });

  const btnRefresh = /** @type {HTMLButtonElement} */ (document.getElementById('btn-refresh-ups'));
  btnRefresh?.addEventListener('click', async () => {
    try {
      btnRefresh.disabled = true;
      btnRefresh.textContent = t('ui.refreshing', 'Refreshing…');
      await fetchAndRenderUpsTelemetry();
      await loadUpsConfigToDrawer();
      showToast(t('toast.ups_telemetry_refreshed', 'UPS readings refreshed.'), 'info'); // nothing was saved (SET-15, Power B8)
    } catch (err) {
      showToast(
        t('upx.refresh_failed', 'The UPS readings were not refreshed: {error}', { error: err?.message || '' }),
        'error'
      );
    } finally {
      btnRefresh.disabled = false;
      setIconLabel(btnRefresh, '🔄', t('mgmt.refresh', 'Refresh'));
    }
  });

  const btnClose = document.getElementById('btn-close-ups-drawer');
  btnClose?.addEventListener('click', (e) => {
    e.preventDefault();
    closeUpsDrawer();
  });

  const overlay = document.getElementById('ups-drawer-overlay');
  overlay?.addEventListener('click', () => {
    closeUpsDrawer();
  });

  const triggerDebouncedSave = (delay = 200) => {
    clearTimeout(upsSaveDebounceTimer);
    upsSaveDebounceTimer = setTimeout(() => {
      saveUpsConfigFromDrawer();
    }, delay);
  };

  const triggerImmediateSave = () => {
    clearTimeout(upsSaveDebounceTimer);
    saveUpsConfigFromDrawer();
  };

  // Slider value listeners + auto-save
  const runtimeSlider = /** @type {HTMLInputElement} */ (document.getElementById('ups-slider-runtime'));
  const runtimeVal = document.getElementById('ups-val-runtime');
  runtimeSlider?.addEventListener('input', () => {
    if (runtimeVal) runtimeVal.textContent = `${runtimeSlider.value} min`;
    updateUpsPolicySummary();
    triggerDebouncedSave(200);
  });
  runtimeSlider?.addEventListener('change', () => {
    updateUpsPolicySummary();
    triggerImmediateSave();
  });

  const batterySlider = /** @type {HTMLInputElement} */ (document.getElementById('ups-slider-battery'));
  const batteryVal = document.getElementById('ups-val-battery');
  batterySlider?.addEventListener('input', () => {
    if (batteryVal) batteryVal.textContent = `${batterySlider.value} %`;
    updateUpsPolicySummary();
    triggerDebouncedSave(200);
  });
  batterySlider?.addEventListener('change', () => {
    updateUpsPolicySummary();
    triggerImmediateSave();
  });

  const timerSlider = /** @type {HTMLInputElement} */ (document.getElementById('ups-slider-timer'));
  const timerVal = document.getElementById('ups-val-timer');
  timerSlider?.addEventListener('input', () => {
    if (timerVal) timerVal.textContent = `${timerSlider.value} sec`;
    updateUpsPolicySummary();
    triggerDebouncedSave(200);
  });
  timerSlider?.addEventListener('change', () => {
    updateUpsPolicySummary();
    triggerImmediateSave();
  });

  // Policy radio auto-save + accordion slider collapse
  const policyRadios = document.querySelectorAll('input[name="ups-policy"]');
  policyRadios.forEach((radio) => {
    radio.addEventListener('change', () => {
      updateUpsPolicySliders();
      triggerImmediateSave();
    });
  });

  // Toggle Safe Shutdown Policy Collapse/Expand
  const btnTogglePolicy = document.getElementById('btn-toggle-ups-policy');
  btnTogglePolicy?.addEventListener('click', () => {
    const policyBody = document.getElementById('ups-policy-body');
    const policySummary = document.getElementById('ups-policy-summary');
    const toggleText = document.getElementById('ups-toggle-policy-text');
    if (!policyBody) return;

    const isCollapsed = policyBody.style.display === 'none';
    if (isCollapsed) {
      policyBody.style.display = 'flex';
      if (policySummary) policySummary.style.display = 'none';
      if (toggleText) toggleText.textContent = t('mgmt.ups_collapse_policy', 'Collapse policy');
      try {
        localStorage.setItem('kiboto_ups_policy_collapsed', '0');
      } catch (_) {}
    } else {
      policyBody.style.display = 'none';
      if (policySummary) policySummary.style.display = 'flex';
      updateUpsPolicySummary();
      if (toggleText) toggleText.textContent = t('mgmt.ups_expand_policy', 'Configure policy');
      try {
        localStorage.setItem('kiboto_ups_policy_collapsed', '1');
      } catch (_) {}
    }
  });

  // Checkbox toggles auto-save
  const chkDocker = document.getElementById('ups-chk-docker');
  chkDocker?.addEventListener('change', () => {
    updateUpsPolicySummary();
    triggerImmediateSave();
  });

  const chkCutpower = document.getElementById('ups-chk-cutpower');
  chkCutpower?.addEventListener('change', () => {
    triggerImmediateSave();
  });

  // Mode radio ports auto-fill, gray-out state, and auto-save
  const modeRadios = document.querySelectorAll('input[name="ups-mode"]');
  modeRadios.forEach((radio) => {
    radio.addEventListener('change', () => {
      const portEl = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-port'));
      if (radio.value === 'apcupsd_client' && portEl && (portEl.value === '3493' || !portEl.value)) {
        portEl.value = '3551';
      } else if (radio.value === 'nut_client' && portEl && (portEl.value === '3551' || !portEl.value)) {
        portEl.value = '3493';
      }
      updateUpsConnCardState(radio.value);
      triggerImmediateSave();
    });
  });

  // Toggle Manual Parameters in Direct USB mode
  const btnToggleParams = document.getElementById('btn-toggle-ups-conn-params');
  btnToggleParams?.addEventListener('click', () => {
    const connCard = document.getElementById('ups-drawer-conn-card');
    if (!connCard) return;
    if (connCard.dataset.manuallyExpanded) {
      delete connCard.dataset.manuallyExpanded;
    } else {
      connCard.dataset.manuallyExpanded = '1';
    }
    const activeMode = document.querySelector('input[name="ups-mode"]:checked')?.value || 'auto';
    updateUpsConnCardState(activeMode);
  });

  // Connection text inputs auto-save
  const connInputs = [
    document.getElementById('ups-cfg-host'),
    document.getElementById('ups-cfg-port'),
    document.getElementById('ups-cfg-name'),
    document.getElementById('ups-cfg-user'),
    document.getElementById('ups-cfg-pass'),
  ];
  connInputs.forEach((input) => {
    if (!input) return;
    input.addEventListener('change', () => {
      triggerImmediateSave();
    });
    input.addEventListener('input', () => {
      triggerDebouncedSave(600);
    });
  });

  // Auto-Discovery
  const btnDiscover = /** @type {HTMLButtonElement} */ (document.getElementById('btn-ups-discover'));
  const discoverContainer = document.getElementById('ups-discover-candidates');
  btnDiscover?.addEventListener('click', async () => {
    try {
      btnDiscover.disabled = true;
      btnDiscover.textContent = t('ui.scanning', 'Scanning…');
      const res = await api.post('/api/ups/discover');
      const candidates = res && Array.isArray(res.candidates) ? res.candidates : [];
      if (!discoverContainer) return;
      if (candidates.length === 0) {
        discoverContainer.innerHTML = `<div style="font-size:var(--kb-fs-xs); color:var(--muted); padding:6px 0;">${t('upx.none_found', 'No active UPS daemons or USB devices detected on local ports.')}</div>`;
        return;
      }
      discoverContainer.innerHTML = candidates
        .map((cand, idx) => {
          const isUsb = Boolean(cand.is_usb || cand.type === 'usb_hid' || cand.mode === 'usb_hid');
          const isApc = !isUsb && (cand.type === 'apcupsd' || cand.type === 'apcupsd_client' || cand.port === 3551);
          const isNut = !isUsb && (cand.type === 'nut' || cand.type === 'nut_client' || cand.port === 3493);
          const typeLabel = isUsb ? 'Direct USB HID' : isApc ? 'APCUPSD NIS' : isNut ? 'NUT Server' : 'USB HID Device';
          const hostPort = isUsb
            ? cand.description || `USB ${cand.vendor_id || ''}:${cand.product_id || ''}`
            : cand.port
              ? `${cand.host}:${cand.port}`
              : cand.path || cand.host || 'local';
          const displayTitle = cand.title || cand.label || typeLabel;
          return `<div class="ups-discover-item" data-idx="${idx}" style="display:flex; justify-content:space-between; align-items:center; background:var(--kb-shade-30); border:1px solid var(--kb-line-8); padding:8px 12px; border-radius:6px; cursor:pointer;">
          <div>
            <div style="font-size:var(--kb-fs-xs); font-weight:600; color:var(--kb-text-strong);">${escapeHtml(displayTitle)}</div>
            <div style="font-size:var(--kb-fs-xs); color:var(--muted);">${escapeHtml(typeLabel)} • <code>${escapeHtml(hostPort)}</code></div>
          </div>
          <button type="button" class="btn-rect is-small">${t('upx.apply', 'Apply')}</button>
        </div>`;
        })
        .join('');

      discoverContainer.querySelectorAll('.ups-discover-item').forEach((item) => {
        item.addEventListener('click', () => {
          const idx = parseInt(item.dataset.idx, 10);
          const cand = candidates[idx];
          if (!cand) return;
          const isUsb = Boolean(cand.is_usb || cand.type === 'usb_hid' || cand.mode === 'usb_hid');
          const isApc = !isUsb && (cand.type === 'apcupsd' || cand.type === 'apcupsd_client' || cand.port === 3551);
          const isNut = !isUsb && (cand.type === 'nut' || cand.type === 'nut_client' || cand.port === 3493);
          const targetMode = isUsb
            ? 'usb_hid'
            : cand.mode || (isApc ? 'apcupsd_client' : isNut ? 'nut_client' : 'auto');
          const radio = document.querySelector(`input[name="ups-mode"][value="${targetMode}"]`);
          if (radio) radio.checked = true;
          const hostEl = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-host'));
          const portEl = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-port'));
          const nameEl = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-name'));
          if (isUsb) {
            if (hostEl) hostEl.value = '';
            if (portEl) portEl.value = '';
          } else {
            if (hostEl && cand.host) hostEl.value = cand.host;
            if (portEl) {
              if (cand.port && cand.port > 0) {
                portEl.value = cand.port;
              } else if (targetMode === 'apcupsd_client') {
                portEl.value = '3551';
              } else if (targetMode === 'nut_client') {
                portEl.value = '3493';
              }
            }
            if (nameEl && cand.ups_name) nameEl.value = cand.ups_name;
          }
          updateUpsConnCardState(targetMode);
          triggerImmediateSave();
          const displayTitle =
            cand.title || cand.label || (isUsb ? 'Direct USB HID' : isApc ? 'APCUPSD' : isNut ? 'NUT' : 'USB HID');
          showToast(
            t('toast.applied_parameters', 'Applied {displayTitle} parameters!', { displayTitle: displayTitle }),
            'info'
          );
        });
      });
    } catch (err) {
      showToast(t('toast.auto_discovery_failed', 'Auto-discovery failed: {error}', { error: err.message }), 'error');
    } finally {
      btnDiscover.disabled = false;
      btnDiscover.textContent = t('mgmt.ups_btn_scan', 'Look for a UPS');
    }
  });

  // Test Connection
  const btnTest = /** @type {HTMLButtonElement} */ (document.getElementById('btn-ups-test-conn'));
  btnTest?.addEventListener('click', async () => {
    try {
      btnTest.disabled = true;
      btnTest.textContent = t('ui.testing', 'Testing…');
      const mode = document.querySelector('input[name="ups-mode"]:checked')?.value || 'auto';
      const host =
        /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-host'))?.value.trim() || '127.0.0.1';
      const port =
        parseInt(/** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-port'))?.value, 10) || 3551;
      const ups_name = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-name'))?.value.trim() || 'ups';
      const username = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-user'))?.value.trim() || '';
      const passwordRaw = /** @type {HTMLInputElement} */ (document.getElementById('ups-cfg-pass'))?.value || '';
      const password = passwordRaw.startsWith('••') ? '' : passwordRaw;
      const isUsbMode = mode === 'usb_hid';

      const res = await api.post('/api/ups/test-connection', {
        mode,
        host: isUsbMode ? '' : host,
        port: isUsbMode ? 0 : port,
        ups_name: isUsbMode ? '' : ups_name,
        username: isUsbMode ? '' : username,
        password: isUsbMode ? '' : password,
      });

      if (res && (res.connected || res.success)) {
        showToast(
          t('toast.connection_successful', 'Connection successful! ({model})', {
            model: res.model || res.status || 'ONLINE',
          }),
          'success'
        );
        btnTest.textContent = t('ui.connected', '✓ Connected');
        setTimeout(() => {
          setIconLabel(btnTest, '🔌', t('mgmt.ups_btn_test_conn', 'Test connection'));
        }, 3000);
      } else {
        showToast(
          t('toast.connection_failed', 'Connection failed: {error}', { error: res.error || 'UPS daemon unreachable' }),
          'error'
        );
        btnTest.textContent = t('ui.failed', '✗ Failed');
        setTimeout(() => {
          setIconLabel(btnTest, '🔌', t('mgmt.ups_btn_test_conn', 'Test connection'));
        }, 3000);
      }
    } catch (err) {
      showToast(t('toast.connection_test_error', 'Connection test error: {error}', { error: err.message }), 'error');
      btnTest.textContent = t('ui.error_2', '✗ Error');
      setTimeout(() => {
        setIconLabel(btnTest, '🔌', t('mgmt.ups_btn_test_conn', 'Test connection'));
      }, 3000);
    } finally {
      btnTest.disabled = false;
    }
  });

  // Legacy save button handler fallback if still rendered in custom views
  const btnSave = document.getElementById('btn-save-ups-config');
  btnSave?.addEventListener('click', async () => {
    await saveUpsConfigFromDrawer();
    closeUpsDrawer();
  });

  // Battery Self-Test
  const btnSelfTest = document.getElementById('btn-run-ups-selftest');
  btnSelfTest?.addEventListener('click', () => {
    showConfirmToast(
      t('ups.selftest_title', 'Run a battery self-test?'),
      t('ups.selftest_msg', 'The UPS runs on its battery for about 10 seconds under the current load to check it.'),
      async () => {
        try {
          showToast(t('toast.initiating_battery_self_test', 'Initiating battery self-test…'), 'info');
          await api.post('/api/ups/self-test');
          showToast(
            t('upx.selftest_accepted', 'The UPS accepted the battery test. Its result shows on the UPS itself.'),
            'success'
          );
          fetchAndRenderUpsTelemetry();
        } catch (err) {
          showToast(t('toast.self_test_failed', 'Self-test failed: {error}', { error: err.message }), 'error');
        }
      },
      null,
      { okText: `🔋 ${t('upx.self_test', 'Run self-test')}`, cancelText: t('common.cancel', 'Cancel') }
    );
  });

  // Outage Simulation Drill
  const btnSimulate = document.getElementById('btn-ups-simulate');
  btnSimulate?.addEventListener('click', () => {
    showConfirmToast(
      t('upx.drill_title', 'Start a practice run?'),
      t(
        'upx.drill_msg',
        'Kiboto acts as if the power went out for 15 seconds and checks who would switch this Kiboto off. Nothing is switched off and no app is closed.'
      ),
      async () => {
        try {
          const res = await api.post('/api/ups/simulate', { duration_sec: 15 });
          if (!res?.simulation_active) {
            showToast(
              t('toast.simulation_failed', 'The practice run did not start: {error}', {
                error: t('upx.state_battery', 'On battery'),
              }),
              'warning'
            );
            fetchAndRenderUpsTelemetry();
            return;
          }
          showToast(t('toast.outage_drill_started_15s', 'Practice run started: 15 seconds.'), 'info');
          // the answer (who switches the NAS off when it is real) stays on the page (SET-15, Power B4)
          renderPracticeLine(res?.practice);
          fetchAndRenderUpsTelemetry();
        } catch (err) {
          showToast(
            t('toast.simulation_failed', 'The practice run did not start: {error}', { error: err.message }),
            'error'
          );
        }
      },
      null,
      { okText: t('ups.start_drill', 'Start practice run'), cancelText: t('common.cancel', 'Cancel') }
    );
  });
  return loadPromise;
}
if (typeof window !== 'undefined') window.initUpsDrawerControls = initUpsDrawerControls;
