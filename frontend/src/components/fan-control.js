/**
 * Kiboto Fan Curve Workstation
 * Interactive SVG curve editor, thermal zone isolation, and PWM profile management.
 */
import { api } from '../api.js';
import { state } from '../state.js';
import { KibotoEventBus } from '../event-bus.js';
import { HARDWARE_READ, mayUse, whenAllowed } from '../route-access.js';
import { applyTranslations, t } from '../i18n.js';

const tr = t; // the curve drag handler has a local `t` (temperature)

/** Why a zone's fans wait in standby, in words. */
export function standbyReason(fc, remaining) {
  if (fc.storage_busy) return t('fan.why_storage', 'Storage busy');
  if (fc.nvme_over_ceiling) return t('fan.why_nvme', 'NVMe cooling');
  if (remaining !== undefined && remaining > 0) return t('fan.why_cooling_s', 'Cooling down {s}s', { s: remaining });
  return t('fan.why_cooling', 'Cooling down');
}
import { showToast } from '../toast.js';
import { manualChange, modeChange, saveFans } from './fan-save.js';
import { FIXED_PCT, askFixedSpeed } from './fan-modes.js';

const $ = (id) => document.getElementById(id);

let isDraggingCurve = false;
let dragIndex = -1;
let _curveInitialized = false;
let _lastCurveSaveTime = 0;
let currentFanProfile = 'auto';
let _localChangeAt = 0; // a change made here wins over the stream for a moment (until it is saved)

/**
 * The Fans tab follows the live stream, so a mode chosen on the Host tab shows here too: the tab
 * used to keep its own stale mode and undo the other choice with its next change (Hardware 6).
 */
export function syncFanModeFromStream(fc, now = Date.now()) {
  const prof = fc && typeof fc.profile === 'string' ? fc.profile.toLowerCase() : '';
  if (!prof || prof === currentFanProfile || now - _localChangeAt < 3000) return false;
  currentFanProfile = prof;
  document
    .querySelectorAll('.fan-profile-btn')
    .forEach((b) => b.classList.toggle('active', /** @type {HTMLElement} */ (b).dataset.fanProfile === prof));
  return true;
}

export function tempToX(t) {
  return 38 + ((Math.max(30, Math.min(60, t)) - 30) / 30) * (285 - 38);
}
export function xToTemp(x) {
  return Math.round(30 + ((x - 38) / (285 - 38)) * 30);
}
export function pctToY(p) {
  const clamped = Math.max(0, Math.min(100, p));
  return 104 - (clamped / 100) * (104 - 20);
}
export function yToPct(y) {
  const rawPct = Math.round(100 - ((y - 20) / (104 - 20)) * 100);
  const clamped = Math.max(0, Math.min(100, rawPct));
  if (clamped > 0 && clamped < 32) {
    return clamped < 16 ? 0 : 32;
  }
  return clamped;
}

export function expandTo6Points(pts) {
  if (!pts || !Array.isArray(pts) || pts.length === 0) {
    return [
      [30, 0],
      [36, 32],
      [42, 48],
      [48, 65],
      [54, 85],
      [60, 100],
    ];
  }
  let current = pts.map((p) => [Number(p[0]), Number(p[1])]);
  if (current.length === 6) return current;
  if (current.length > 6) return current.slice(0, 6);

  while (current.length < 6) {
    let maxGap = -1;
    let insertIdx = 1;
    for (let i = 0; i < current.length - 1; i++) {
      const gap = current[i + 1][0] - current[i][0];
      if (gap > maxGap) {
        maxGap = gap;
        insertIdx = i + 1;
      }
    }
    const prev = current[insertIdx - 1];
    const next = current[insertIdx];
    const newT = Math.round((prev[0] + next[0]) / 2);
    const span = Math.max(1, next[0] - prev[0]);
    const ratio = (newT - prev[0]) / span;
    const newP = Math.round(prev[1] + ratio * (next[1] - prev[1]));
    current.splice(insertIdx, 0, [newT, newP]);
  }
  return current;
}

/** A point typed into the curve fields, kept in order like a dragged one (Hardware 2): the first
 *  and last stay at 30 and 60 °C, each point between its neighbours, a hotter point never slower. */
export function applyTypedPoint(pts, i, temp, pct) {
  const out = pts.map((p) => [...p]);
  let tt = Math.round(Number(temp));
  let pp = Math.round(Number(pct));
  if (!Number.isFinite(tt)) tt = out[i][0];
  if (!Number.isFinite(pp)) pp = out[i][1];
  tt = Math.max(30, Math.min(60, tt));
  pp = Math.max(0, Math.min(100, pp));
  if (i > 0) tt = Math.max(tt, out[i - 1][0] + 1);
  if (i < out.length - 1) tt = Math.min(tt, out[i + 1][0] - 1);
  if (i === 0) tt = 30;
  if (i === out.length - 1) tt = 60;
  if (i > 0) pp = Math.max(pp, out[i - 1][1]);
  if (i < out.length - 1) pp = Math.min(pp, out[i + 1][1]);
  out[i] = [tt, pp];
  return out;
}

function numberField(doc, i, part, max, label) {
  const input = Object.assign(doc.createElement('input'), {
    type: 'number',
    min: part === 'temp' ? '30' : '0',
    max,
    step: '1',
  });
  input.dataset.point = String(i);
  input.dataset.part = part;
  input.setAttribute('aria-label', label);
  return input;
}

function unit(doc, text) {
  const span = doc.createElement('span');
  span.className = 'curve-field-unit';
  span.textContent = text;
  return span;
}

/** The six points as number fields beside the graph (Hardware 2): typed values, or the graph's. */
export function renderCurveFields(doc = document) {
  const box = doc.getElementById('curve-fields');
  if (!box) return;
  const pts = state.curvePoints || [];
  if (box.children.length !== pts.length) {
    box.replaceChildren(
      ...pts.map((_, i) => {
        const row = doc.createElement('div');
        row.className = 'curve-field';
        const name = doc.createElement('span');
        name.textContent = t('fan.field_point', 'Point {n}', { n: i + 1 });
        const temp = numberField(
          doc,
          i,
          'temp',
          '60',
          t('fan.field_temp', 'Point {n}: temperature in °C', { n: i + 1 })
        );
        temp.readOnly = i === 0 || i === pts.length - 1; // the curve always spans 30 to 60 °C
        const pct = numberField(doc, i, 'pct', '100', t('fan.field_pct', 'Point {n}: fan speed in %', { n: i + 1 }));
        row.append(name, temp, unit(doc, '°C'), pct, unit(doc, '%'));
        return row;
      })
    );
  }
  box.querySelectorAll('input').forEach((node) => {
    const input = /** @type {HTMLInputElement} */ (node);
    if (doc.activeElement === input) return;
    const point = pts[Number(input.dataset.point)] || [];
    input.value = String(input.dataset.part === 'temp' ? point[0] : point[1]);
  });
}

/** Inviolable thermal safety clamps enforced by the controller: HDD 55 °C, NVMe 75 °C, CPU 80 °C. */
export const THERMAL_CLAMPS = Object.freeze({ hdd: 55, nvme: 75, cpu: 80 });

/** Active safety clamp metadata for the selected zone filter. */
export function safetyClampForZone(zone = state.selectedZoneFilter) {
  if (zone === 'cpu') return { kind: 'cpu', tempC: THERMAL_CLAMPS.cpu, short: 'CPU 80°C' };
  if (zone === 'nvme') return { kind: 'nvme', tempC: THERMAL_CLAMPS.nvme, short: 'NVMe 75°C' };
  return { kind: 'hdd', tempC: THERMAL_CLAMPS.hdd, short: 'HDD 55°C' };
}

function ensureSvgEl(svg, id, tag, cls) {
  let el = svg.querySelector(`#${id}`);
  if (!el) {
    el = document.createElementNS('http://www.w3.org/2000/svg', tag);
    el.id = id;
    if (cls) el.setAttribute('class', cls);
    svg.appendChild(el);
  }
  return el;
}

/** Draws the shaded thermal safety-clamp boundary on the fan curve SVG (HDD 55 °C, NVMe 75 °C, CPU 80 °C). */
export function renderSafetyClampMarkers(
  svg = document.querySelector('.fan-curve-svg'),
  zone = state.selectedZoneFilter
) {
  if (!svg) return null;
  const clamp = safetyClampForZone(zone);
  const cx = clamp.tempC <= 60 ? tempToX(clamp.tempC) : 285;
  const width = clamp.tempC <= 60 ? Math.max(0, 285 - cx) : 10;
  const rectX = clamp.tempC <= 60 ? cx : 275;

  const zoneRect = ensureSvgEl(svg, 'curve-clamp-zone', 'rect', 'fan-clamp-zone');
  zoneRect.setAttribute('x', String(rectX));
  zoneRect.setAttribute('y', '20');
  zoneRect.setAttribute('width', String(width));
  zoneRect.setAttribute('height', '84');
  zoneRect.setAttribute('data-clamp-kind', clamp.kind);
  zoneRect.setAttribute('data-clamp-temp', String(clamp.tempC));

  const line = ensureSvgEl(svg, 'curve-clamp-line', 'line', 'fan-clamp-line');
  line.setAttribute('x1', String(cx));
  line.setAttribute('x2', String(cx));
  line.setAttribute('y1', '20');
  line.setAttribute('y2', '104');
  line.setAttribute('data-clamp-temp', String(clamp.tempC));

  const lbl = ensureSvgEl(svg, 'curve-clamp-label', 'text', 'fan-clamp-label');
  lbl.setAttribute('x', String(Math.min(cx - 3, 282)));
  lbl.setAttribute('y', '29');
  lbl.setAttribute('text-anchor', 'end');
  lbl.textContent = clamp.short;
  return clamp;
}

/** Positions the unified live operating-point dot (current_temp, current_pwm%) on the curve SVG. */
export function updateLiveOperatingDot(
  fc,
  svg = document.querySelector('.fan-curve-svg'),
  zone = state.selectedZoneFilter
) {
  if (!svg || !fc) return null;
  const finite = (v, fallback = 0) => {
    const n = Number(v);
    return Number.isFinite(n) ? n : fallback;
  };
  let temp = Math.max(finite(fc.zone1_temp, 0), finite(fc.zone2_temp, 0));
  let pwmRaw = Math.max(finite(fc.zone1_pwm, 0), finite(fc.zone2_pwm, 0));
  if (zone === 'zone1') {
    temp = finite(fc.zone1_temp, 0);
    pwmRaw = finite(fc.zone1_pwm, 0);
  } else if (zone === 'zone2') {
    temp = finite(fc.zone2_temp, 0);
    pwmRaw = finite(fc.zone2_pwm, 0);
  } else if (zone === 'cpu') {
    temp = finite(fc.cpu_temp, 0);
    pwmRaw = finite(fc.cpu_pwm, 85);
  }
  if (!Number.isFinite(temp) || !Number.isFinite(pwmRaw)) return null;
  const pct = pwmRaw <= 0 ? 0 : Math.max(0, Math.min(100, Math.round((Math.min(183, pwmRaw) / 183) * 100)));
  const x = tempToX(temp);
  const y = pct === 0 ? 104 : pctToY(pct);
  const dot = ensureSvgEl(svg, 'curve-live-dot', 'circle', 'fan-live-dot');
  dot.setAttribute('cx', String(x));
  dot.setAttribute('cy', String(y));
  dot.setAttribute('r', '5.5');
  dot.setAttribute('data-live-temp', String(Math.round(temp)));
  dot.setAttribute('data-live-pct', String(pct));
  return { x, y, temp, pct };
}

export function renderCurveLines() {
  const pts = state.curvePoints;
  const path = $('curve-svg-path') || $('fan-curve-path');
  const area = $('curve-area-path') || $('fan-curve-area');
  if (!path || !area) return;

  const svgCoords = pts.map((p) => [tempToX(p[0]), pctToY(p[1])]);

  let d = `M ${svgCoords[0][0]} ${svgCoords[0][1]}`;
  for (let i = 1; i < svgCoords.length; i++) {
    d += ` L ${svgCoords[i][0]} ${svgCoords[i][1]}`;
  }
  path.setAttribute('d', d);

  const dArea = `${d} L ${svgCoords[svgCoords.length - 1][0]} 104 L ${svgCoords[0][0]} 104 Z`;
  area.setAttribute('d', dArea);
  renderSafetyClampMarkers(path.closest('svg'));

  for (let i = 0; i < 6; i++) {
    const handle = $(`ch-${i}`);
    if (handle) {
      if (i < svgCoords.length) {
        handle.setAttribute('cx', String(svgCoords[i][0]));
        handle.setAttribute('cy', String(svgCoords[i][1]));
        handle.setAttribute(
          'title',
          t('fan.node', 'Point {n}: {temp}°C → {pct}% PWM', { n: i + 1, temp: pts[i][0], pct: pts[i][1] })
        );
        handle.style.display = 'block';
      } else {
        handle.style.display = 'none';
      }
    }
  }

  renderCurveFields();
  const rangeVal = $('fan-curve-range-val');
  if (rangeVal && pts.length >= 2) {
    rangeVal.textContent = t('fan.ramp', 'Ramp: {from}°C – {to}°C ({low}% – {high}%)', {
      from: pts[1][0],
      to: pts[pts.length - 2][0],
      low: pts[1][1],
      high: pts[pts.length - 2][1],
    });
  }
}

export function updateFanCurveWorkstation(s) {
  if (!s || !s.fan_control) return;
  const fc = s.fan_control;
  syncFanModeFromStream(fc);

  if ($('zp-z1-temp')) $('zp-z1-temp').textContent = `${fc.zone1_temp}°C`;
  if ($('zp-z1-pwm')) {
    const el = $('zp-z1-pwm');
    if (fc.zone1_zero_rpm || fc.zone1_pwm === 0) {
      el.textContent = t('fan.pwm_passive', 'PWM: 0 (PASSIVE)');
      el.dataset.tone = 'ok';
    } else {
      el.textContent = `PWM: ${fc.zone1_pwm}`;
      el.dataset.tone = 'plain';
    }
  }
  if ($('zp-z2-temp')) $('zp-z2-temp').textContent = `${fc.zone2_temp}°C`;
  if ($('zp-z2-pwm')) {
    const el = $('zp-z2-pwm');
    if (fc.zone2_zero_rpm || fc.zone2_pwm === 0) {
      el.textContent = t('fan.pwm_passive', 'PWM: 0 (PASSIVE)');
      el.dataset.tone = 'ok';
    } else {
      el.textContent = `PWM: ${fc.zone2_pwm}`;
      el.dataset.tone = 'plain';
    }
  }
  if ($('zp-cpu-temp')) $('zp-cpu-temp').textContent = `${fc.cpu_temp}°C`;
  if ($('zp-cpu-pwm'))
    $('zp-cpu-pwm').textContent = fc.ctrl_cpu_fan ? `PWM: ${fc.cpu_pwm}` : t('fan.bios_auto', 'Set by the mainboard');

  const hBadge = $('hysteresis-badge');
  if (hBadge) {
    if (fc.disk_hold_remaining > 0) {
      hBadge.textContent = t('fan.hold_active', 'Waiting for the drives ({s}s)', { s: fc.disk_hold_remaining });
      hBadge.dataset.tone = 'warn';
    } else if (fc.ctrl_cpu_fan && fc.cpu_hold_remaining > 0) {
      hBadge.textContent = t('fan.cpu_hold', 'Waiting for the processor ({s}s)', { s: fc.cpu_hold_remaining });
      hBadge.dataset.tone = 'warn';
    } else {
      hBadge.textContent = t('fan.hold_ready', 'Ready');
      hBadge.dataset.tone = 'ok';
    }
  }

  const badgeZ1 = $('zero-rpm-badge-z1');
  const badgeZ2 = $('zero-rpm-badge-z2');
  if (badgeZ1) {
    if (fc.zone1_zero_rpm) {
      badgeZ1.textContent = t('ui.zone_1_passive_0_rpm', 'Left fan: stopped');
      badgeZ1.dataset.tone = 'ok';
    } else if (fc.zone1_standby) {
      badgeZ1.textContent = t('fan.standby', 'Fan {zone}: stopped ({why})', {
        zone: 1,
        why: standbyReason(fc, fc.zone1_standby_rem),
      });
      badgeZ1.dataset.tone = 'warn';
    } else {
      badgeZ1.textContent = t('ui.zone_1_active_spinning', 'Left fan: spinning');
      badgeZ1.dataset.tone = 'ok';
    }
  }
  if (badgeZ2) {
    if (fc.zone2_zero_rpm) {
      badgeZ2.textContent = t('ui.zone_2_passive_0_rpm', 'Right fan: stopped');
      badgeZ2.dataset.tone = 'ok';
    } else if (fc.zone2_standby) {
      badgeZ2.textContent = t('fan.standby', 'Fan {zone}: stopped ({why})', {
        zone: 2,
        why: standbyReason(fc, fc.zone2_standby_rem),
      });
      badgeZ2.dataset.tone = 'warn';
    } else {
      badgeZ2.textContent = t('ui.zone_2_active_spinning', 'Right fan: spinning');
      badgeZ2.dataset.tone = 'ok';
    }
  }

  if (fc.zero_rpm_stop_delay !== undefined) {
    const zeroRpmDelaySlider = /** @type {HTMLInputElement} */ ($('zero-rpm-delay-slider'));
    const zeroRpmDelayValDisplay = $('zero-rpm-delay-val-display');
    if (zeroRpmDelaySlider && document.activeElement !== zeroRpmDelaySlider) {
      zeroRpmDelaySlider.value = fc.zero_rpm_stop_delay;
      if (zeroRpmDelayValDisplay) zeroRpmDelayValDisplay.textContent = `${fc.zero_rpm_stop_delay}s`;
    }
  }
  if (fc.cpu_hold_secs !== undefined) {
    const cpuHoldSlider = /** @type {HTMLInputElement} */ ($('cpu-hold-slider'));
    const cpuHoldValDisplay = $('cpu-hold-val-display');
    if (cpuHoldSlider && document.activeElement !== cpuHoldSlider) {
      cpuHoldSlider.value = fc.cpu_hold_secs;
      if (cpuHoldValDisplay) cpuHoldValDisplay.textContent = `${fc.cpu_hold_secs}s`;
    }
  }

  const fanStatusBadge = $('fan-status-badge');
  if (fanStatusBadge && fc.driver_mode) {
    if (fc.driver_mode === 'mmio') {
      fanStatusBadge.textContent = t('fan.mmio', 'Direct access');
      fanStatusBadge.title = t(
        'ui.direct_mmio_memory_access_userspace',
        'Direct MMIO Memory Access (Userspace Fallback - No kernel module needed)'
      );
      fanStatusBadge.dataset.tone = 'ok';
    } else if (fc.driver_mode === 'bios') {
      fanStatusBadge.textContent = t('fan.bios', 'RUN BY THE BOARD');
      fanStatusBadge.title = t(
        'fan.bios_title',
        "Kiboto only reads the fans on this PC; the board's own settings run them."
      );
      fanStatusBadge.dataset.tone = 'plain';
    } else if (fc.driver_mode === 'host') {
      fanStatusBadge.textContent = t('fan.host', 'RUN BY YOUR SYSTEM');
      fanStatusBadge.title = t('fan.host_title', 'Your system runs the fans; Kiboto only shows their speed.');
      fanStatusBadge.dataset.tone = 'plain';
    } else if (fc.driver_mode === 'hwmon') {
      fanStatusBadge.textContent = t('fan.hwmon', 'KERNEL HWMON');
      fanStatusBadge.title = t('ui.kernel_module_hwmon_driver_active', 'Kernel module hwmon driver active');
      fanStatusBadge.dataset.tone = 'ok';
    } else {
      fanStatusBadge.textContent = 'ONLINE';
      fanStatusBadge.title = '';
      fanStatusBadge.dataset.tone = 'plain';
    }
  }

  const curveUpdateCooldown = Date.now() - _lastCurveSaveTime < 5000;
  if (!isDraggingCurve && !curveUpdateCooldown) {
    if (fc.curve_points && fc.curve_points.length > 0) {
      const normalizedPts = expandTo6Points(fc.curve_points);
      if (JSON.stringify(state.curvePoints) !== JSON.stringify(normalizedPts)) {
        state.setCurvePoints(normalizedPts);
      }
      _curveInitialized = true;
    } else if (!_curveInitialized) {
      const tMin = fc.temp_min || 37;
      const tMax = fc.temp_max || 50;
      state.setCurvePoints(
        expandTo6Points([
          [30, 32],
          [tMin, 32],
          [tMax, 100],
          [60, 100],
        ])
      );
      _curveInitialized = true;
    }
  }

  renderCurveLines();

  const svgZ1X = tempToX(fc.zone1_temp);
  const normZ1Pwm = Math.max(0, Math.min(183, fc.zone1_pwm));
  const svgZ1Y = normZ1Pwm === 0 ? 104 : pctToY((normZ1Pwm / 183) * 100);

  const svgZ2X = tempToX(fc.zone2_temp);
  const normZ2Pwm = Math.max(0, Math.min(183, fc.zone2_pwm));
  const svgZ2Y = normZ2Pwm === 0 ? 104 : pctToY((normZ2Pwm / 183) * 100);

  const svgCpuX = tempToX(fc.cpu_temp);
  const normCpuPwm = Math.max(58, Math.min(183, fc.cpu_pwm || 85));
  const svgCpuY = pctToY((normCpuPwm / 183) * 100);

  const dotZ1 = $('curve-dot-z1');
  const dotZ2 = $('curve-dot-z2');
  const dotCpu = $('curve-dot-cpu');

  if (dotZ1) {
    dotZ1.setAttribute('cx', String(svgZ1X));
    dotZ1.setAttribute('cy', String(svgZ1Y));
    dotZ1.style.display = state.selectedZoneFilter === 'all' || state.selectedZoneFilter === 'zone1' ? 'block' : 'none';
  }

  if (dotZ2) {
    dotZ2.setAttribute('cx', String(svgZ2X));
    dotZ2.setAttribute('cy', String(svgZ2Y));
    dotZ2.style.display = state.selectedZoneFilter === 'all' || state.selectedZoneFilter === 'zone2' ? 'block' : 'none';
  }

  if (dotCpu) {
    dotCpu.setAttribute('cx', String(svgCpuX));
    dotCpu.setAttribute('cy', String(svgCpuY));
    dotCpu.style.display = state.selectedZoneFilter === 'all' || state.selectedZoneFilter === 'cpu' ? 'block' : 'none';
  }

  updateLiveOperatingDot(fc);

  const readout = $('curve-readout-text');
  if (readout) {
    if (state.selectedZoneFilter === 'zone1') {
      readout.textContent = t('fan.only_zone', 'Zone {zone} only: {temp}°C ({pwm} PWM)', {
        zone: 1,
        temp: fc.zone1_temp,
        pwm: fc.zone1_pwm,
      });
    } else if (state.selectedZoneFilter === 'zone2') {
      readout.textContent = t('fan.only_zone', 'Zone {zone} only: {temp}°C ({pwm} PWM)', {
        zone: 2,
        temp: fc.zone2_temp,
        pwm: fc.zone2_pwm,
      });
    } else if (state.selectedZoneFilter === 'cpu') {
      readout.textContent = t('fan.only_cpu', 'CPU only: {temp}°C ({pwm} PWM)', {
        temp: fc.cpu_temp,
        pwm: fc.cpu_pwm || t('fan.auto', 'Auto'),
      });
    } else {
      const maxDisk = Math.max(fc.zone1_temp, fc.zone2_temp);
      readout.textContent = t('fan.all_zones', 'All zones: hottest bay {temp}°C', { temp: maxDisk });
    }
  }
}

export function setZoneFilter(filterKey) {
  state.setZoneFilter(filterKey);

  const colZ1 = $('fan-col-zone1');
  const colZ2 = $('fan-col-zone2');
  const colCpu = $('fan-col-cpu');
  const btnReset = $('btn-reset-curve');
  const instruction = $('curve-filter-instruction');

  if (colZ1) colZ1.classList.toggle('active-zone-filter', filterKey === 'zone1');
  if (colZ2) colZ2.classList.toggle('active-zone-filter', filterKey === 'zone2');
  if (colCpu) colCpu.classList.toggle('active-zone-filter', filterKey === 'cpu');

  if (btnReset) {
    btnReset.style.display = filterKey !== 'all' ? 'inline-block' : 'none';
  }

  if (instruction) {
    if (filterKey === 'all') {
      instruction.textContent = t(
        'settings.fan_curve_desc',
        'Displaying all thermal zones. Click a zone tachometer above or below to isolate.'
      );
    } else {
      const nameMap = {
        zone1: t('fan.zone1', 'Zone 1 (left bays)'),
        zone2: t('fan.zone2', 'Zone 2 (right bays)'),
        cpu: t('fan.cpu', 'CPU package'),
      };
      instruction.textContent = t('fan.filtered', 'Showing {zone} only. The other zones are hidden on the graph.', {
        zone: nameMap[filterKey],
      });
    }
  }

  if (state.latestStats) updateFanCurveWorkstation(state.latestStats);
}

/** Reads the fans only for an account that may (kidview): the front panel's own page has none. */
const whenReadable = (fn) => whenAllowed(HARDWARE_READ, fn, state.isLcdDirect);

export function initFanControl() {
  whenReadable(() => import('./fan-board.js').then((m) => m.initFanBoard()).catch(() => {}));
  const colZ1 = $('fan-col-zone1');
  const colZ2 = $('fan-col-zone2');
  const colCpu = $('fan-col-cpu');
  const legZ1 = $('leg-item-z1');
  const legZ2 = $('leg-item-z2');
  const legCpu = $('leg-item-cpu');
  const btnReset = $('btn-reset-curve');
  const fanProfileBtns = document.querySelectorAll('.fan-profile-btn');
  const fanPwmSlider = /** @type {HTMLInputElement} */ ($('fan-pwm-slider'));
  const fanPwmVal = $('fan-pwm-val-display') || $('fan-pwm-val');
  const cpuFanToggle = /** @type {HTMLInputElement} */ ($('cpu-fan-toggle')) || $('fan-ctrl-cpu');
  const zeroRpmToggle = /** @type {HTMLInputElement} */ ($('zero-rpm-toggle'));
  const cpuHoldSlider = /** @type {HTMLInputElement} */ ($('cpu-hold-slider'));
  const cpuHoldValDisplay = $('cpu-hold-val-display');
  const zeroRpmDelaySlider = /** @type {HTMLInputElement} */ ($('zero-rpm-delay-slider'));
  const zeroRpmDelayValDisplay = $('zero-rpm-delay-val-display');
  const fanCurveSvg = document.querySelector('.fan-curve-svg');

  let fanPwmDebounce = null;
  let cpuHoldDebounce = null;
  let zeroRpmDelayDebounce = null;

  const toggleFilter = (key) => {
    setZoneFilter(state.selectedZoneFilter === key ? 'all' : key);
  };

  if (colZ1) colZ1.addEventListener('click', () => toggleFilter('zone1'));
  if (colZ2) colZ2.addEventListener('click', () => toggleFilter('zone2'));
  if (colCpu) colCpu.addEventListener('click', () => toggleFilter('cpu'));

  if (legZ1) legZ1.addEventListener('click', () => toggleFilter('zone1'));
  if (legZ2) legZ2.addEventListener('click', () => toggleFilter('zone2'));
  if (legCpu) legCpu.addEventListener('click', () => toggleFilter('cpu'));

  if (btnReset) btnReset.addEventListener('click', () => setZoneFilter('all'));

  function updateFanUiState(profile, pct) {
    currentFanProfile = profile;
    fanProfileBtns.forEach((b) => b.classList.toggle('active', b.dataset.fanProfile === profile));
    if (fanPwmSlider && pct !== undefined) {
      fanPwmSlider.value = pct;
    }
    if (fanPwmVal) {
      if (profile === 'manual') {
        const val = pct !== undefined ? pct : fanPwmSlider ? fanPwmSlider.value : 60;
        fanPwmVal.textContent = t('fan.manual_active', 'Fixed {pct} %', { pct: val });
        fanPwmVal.dataset.tone = 'ok';
        fanPwmVal.style.opacity = '1';
        fanPwmVal.style.fontWeight = '700';
      } else {
        fanPwmVal.textContent = t('ui.auto_curve', 'Auto Curve');
        fanPwmVal.dataset.tone = 'plain';
        fanPwmVal.style.opacity = '0.5';
        fanPwmVal.style.fontWeight = '500';
      }
    }
  }

  /** Saves one change (only its own fields) and draws what the server now holds. */
  function saveChange(change) {
    return saveFans(change, {
      onSaved: (data) => {
        updateFanUiState(data.profile, data.manual_pct);
        if (zeroRpmToggle && data.zero_rpm_enabled !== undefined) zeroRpmToggle.checked = !!data.zero_rpm_enabled;
        if (cpuFanToggle && data.ctrl_cpu_fan !== undefined) cpuFanToggle.checked = !!data.ctrl_cpu_fan;
      },
      reread: () => fetchFanState(),
    });
  }

  async function fetchFanState() {
    try {
      const data = await api.get('/api/fans');
      const prof = data.profile || 'auto';
      const pct = data.manual_pct !== undefined ? data.manual_pct : 60;
      const tMin = data.temp_min !== undefined ? data.temp_min : 37;
      const tMax = data.temp_max !== undefined ? data.temp_max : 50;

      if (cpuFanToggle) cpuFanToggle.checked = !!data.ctrl_cpu_fan;
      if (zeroRpmToggle) zeroRpmToggle.checked = !!data.zero_rpm_enabled;
      if (cpuHoldSlider && data.cpu_hold_secs !== undefined) {
        cpuHoldSlider.value = data.cpu_hold_secs;
        if (cpuHoldValDisplay) cpuHoldValDisplay.textContent = `${data.cpu_hold_secs}s`;
      }
      if (zeroRpmDelaySlider && data.zero_rpm_stop_delay !== undefined) {
        zeroRpmDelaySlider.value = data.zero_rpm_stop_delay;
        if (zeroRpmDelayValDisplay) zeroRpmDelayValDisplay.textContent = `${data.zero_rpm_stop_delay}s`;
      }
      if (data.curve_points && data.curve_points.length > 0) {
        state.setCurvePoints(expandTo6Points(data.curve_points));
      } else {
        state.setCurvePoints(
          expandTo6Points([
            [30, 32],
            [tMin, 32],
            [tMax, 100],
            [60, 100],
          ])
        );
      }
      renderCurveLines();

      const crv = $('fan-curve-range-val');
      if (crv) crv.textContent = t('fan.ramp_short', 'Ramp: {from}°C – {to}°C', { from: tMin, to: tMax });

      updateFanUiState(prof, pct);
    } catch (e) {
      console.warn('Failed to fetch fans', e);
    }
  }

  whenReadable(fetchFanState);

  if (cpuFanToggle) {
    cpuFanToggle.addEventListener('change', (e) => {
      saveChange({ ctrl_cpu_fan: /** @type {HTMLInputElement} */ (e.target).checked });
    });
  }

  if (cpuHoldSlider) {
    cpuHoldSlider.addEventListener('input', (e) => {
      const val = parseInt(/** @type {HTMLInputElement} */ (e.target).value, 10);
      if (cpuHoldValDisplay) cpuHoldValDisplay.textContent = `${val}s`;
      clearTimeout(cpuHoldDebounce);
      cpuHoldDebounce = setTimeout(async () => {
        await saveChange({ cpu_hold_secs: val });
      }, 250);
    });
  }

  if (zeroRpmToggle) {
    zeroRpmToggle.addEventListener('change', (e) => {
      saveChange({ zero_rpm_enabled: /** @type {HTMLInputElement} */ (e.target).checked });
    });
  }

  if (zeroRpmDelaySlider) {
    zeroRpmDelaySlider.addEventListener('input', (e) => {
      const val = parseInt(/** @type {HTMLInputElement} */ (e.target).value, 10);
      if (zeroRpmDelayValDisplay) zeroRpmDelayValDisplay.textContent = `${val}s`;
      clearTimeout(zeroRpmDelayDebounce);
      zeroRpmDelayDebounce = setTimeout(async () => {
        await saveChange({ zero_rpm_stop_delay: val });
      }, 250);
    });
  }

  fanProfileBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      const pr = btn.dataset.fanProfile;
      const apply = () => {
        _localChangeAt = Date.now();
        updateFanUiState(pr, FIXED_PCT[pr] ?? 60);
        saveChange(modeChange(pr));
      };
      // a fixed speed does not follow the temperature: ask first (SET-15, Hardware 1)
      if (pr in FIXED_PCT) askFixedSpeed(FIXED_PCT[pr], apply);
      else apply();
    });
  });

  if (fanPwmSlider) {
    // the number follows the slider; the speed is applied on release, after asking (Hardware 1)
    const slider = /** @type {HTMLInputElement} */ (fanPwmSlider);
    slider.addEventListener('input', () => {
      if (fanPwmVal)
        fanPwmVal.textContent = t('fan.manual_active', 'Fixed {pct} %', { pct: parseInt(slider.value, 10) });
    });
    slider.addEventListener('change', () => {
      const val = parseInt(slider.value, 10);
      clearTimeout(fanPwmDebounce);
      askFixedSpeed(
        val,
        () => {
          _localChangeAt = Date.now();
          updateFanUiState('manual', val);
          saveChange(manualChange(val));
        },
        () => fetchFanState()
      );
    });
  }

  if (fanCurveSvg) {
    fanCurveSvg.querySelectorAll('.curve-handle').forEach((handle) => {
      /** @type {HTMLElement} */ (handle).style.touchAction = 'none';
    });

    let _curveRafId = 0;
    /** @type {DOMRect | null} */
    let _dragRect = null;
    /** @type {number | null} */
    let _activePointerId = null;
    /** @type {Element | null} */
    let _captureHandle = null;
    let _pendingClientX = 0;
    let _pendingClientY = 0;
    let _hasPendingMove = false;
    let _dragBound = false;

    const preventDragTouchScroll = (/** @type {TouchEvent} */ e) => {
      if (isDraggingCurve && e.cancelable) e.preventDefault();
    };

    function applyCurvePoint() {
      _curveRafId = 0;
      if (!isDraggingCurve || dragIndex < 0 || !_hasPendingMove) return;
      _hasPendingMove = false;
      const rect = _dragRect && _dragRect.width && _dragRect.height ? _dragRect : fanCurveSvg.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const svgX = (_pendingClientX - rect.left) * (300 / rect.width);
      const svgY = (_pendingClientY - rect.top) * (140 / rect.height);

      let t = Math.max(30, Math.min(60, xToTemp(svgX)));
      let p = Math.max(0, Math.min(100, yToPct(svgY)));

      const pts = [...state.curvePoints];
      if (dragIndex > 0) t = Math.max(t, pts[dragIndex - 1][0] + 1);
      if (dragIndex < pts.length - 1) t = Math.min(t, pts[dragIndex + 1][0] - 1);

      // Enforce monotonicity: higher temperature points must have >= fan PWM
      if (dragIndex > 0) p = Math.max(p, pts[dragIndex - 1][1]);
      if (dragIndex < pts.length - 1) p = Math.min(p, pts[dragIndex + 1][1]);

      if (dragIndex === 0) t = 30;
      if (dragIndex === pts.length - 1) t = 60;

      pts[dragIndex] = [t, p];
      state.setCurvePoints(pts);
      renderCurveLines();

      const readout = $('curve-readout-text');
      if (readout) {
        readout.textContent = tr('fan.dragging', 'Moving point {n}: {temp}°C • {pct}% PWM', {
          n: dragIndex + 1,
          temp: t,
          pct: p,
        });
      }
    }

    function detachCurveDrag() {
      if (_curveRafId && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(_curveRafId);
        _curveRafId = 0;
      }
      if (_dragBound) {
        _dragBound = false;
        window.removeEventListener('pointermove', onCurveMove);
        window.removeEventListener('pointerup', onCurveUp);
        window.removeEventListener('pointercancel', onCurveUp);
        window.removeEventListener('blur', onCurveUp);
        window.removeEventListener('touchmove', preventDragTouchScroll);
      }
      if (_captureHandle) {
        _captureHandle.removeEventListener('lostpointercapture', onCurveUp);
        if (_activePointerId !== null) {
          try {
            /** @type {any} */ (_captureHandle).releasePointerCapture?.(_activePointerId);
          } catch (_) {}
        }
        _captureHandle = null;
      }
      _activePointerId = null;
      _dragRect = null;
    }

    function onCurveMove(e) {
      if (!isDraggingCurve || dragIndex < 0) return;
      if (_activePointerId !== null && e.pointerId !== undefined && e.pointerId !== _activePointerId) return;
      if (e.cancelable) e.preventDefault();
      _pendingClientX = e.clientX;
      _pendingClientY = e.clientY;
      _hasPendingMove = true;
      if (_curveRafId) return;
      if (typeof requestAnimationFrame === 'function') _curveRafId = requestAnimationFrame(applyCurvePoint);
      else applyCurvePoint();
    }

    function onCurveUp(e) {
      if (!isDraggingCurve) {
        detachCurveDrag();
        return;
      }
      if (
        e &&
        e.type !== 'blur' &&
        e.type !== 'lostpointercapture' &&
        _activePointerId !== null &&
        e.pointerId !== undefined &&
        e.pointerId !== _activePointerId
      ) {
        return;
      }
      if (_curveRafId && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(_curveRafId);
        _curveRafId = 0;
      }
      if (_hasPendingMove) applyCurvePoint();
      detachCurveDrag();
      dragIndex = -1;
      _lastCurveSaveTime = Date.now();
      const savedPoints = state.curvePoints.map((p) => [...p]);
      saveChange({ curve_points: savedPoints }).finally(() => {
        state.setCurvePoints(savedPoints);
        isDraggingCurve = false;
      });
    }

    fanCurveSvg.addEventListener('pointerdown', (e) => {
      const target = /** @type {HTMLElement | null} */ (e.target);
      if (!target?.classList?.contains('curve-handle')) return;
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      if (dragIndex >= 0 || _captureHandle) return;
      target.style.touchAction = 'none';
      if (e.cancelable) e.preventDefault();
      isDraggingCurve = true;
      dragIndex = parseInt(target.id.replace('ch-', ''), 10);
      _activePointerId = e.pointerId !== undefined ? e.pointerId : null;
      _dragRect = fanCurveSvg.getBoundingClientRect();
      _captureHandle = target;
      _hasPendingMove = false;
      try {
        if (_activePointerId !== null) target.setPointerCapture?.(_activePointerId);
      } catch (_) {}
      target.addEventListener('lostpointercapture', onCurveUp);
      if (!_dragBound) {
        _dragBound = true;
        window.addEventListener('pointermove', onCurveMove);
        window.addEventListener('pointerup', onCurveUp);
        window.addEventListener('pointercancel', onCurveUp);
        window.addEventListener('blur', onCurveUp);
        window.addEventListener('touchmove', preventDragTouchScroll, { passive: false });
      }
    });
  }

  // the curve's points typed in (Hardware 2), saved like a dragged point; the recommended curve is Balanced
  $('curve-fields')?.addEventListener('change', (e) => {
    const input = /** @type {HTMLInputElement} */ (e.target);
    if (!input?.dataset?.point) return;
    const [temp, pct] = /** @type {NodeListOf<HTMLInputElement>} */ (
      input.closest('.curve-field').querySelectorAll('input')
    );
    const pts = applyTypedPoint(state.curvePoints, Number(input.dataset.point), temp.value, pct.value);
    state.setCurvePoints(pts);
    renderCurveLines();
    _lastCurveSaveTime = Date.now();
    saveChange({ curve_points: pts.map((p) => [...p]) });
  });
  $('btn-curve-recommended')?.addEventListener('click', () => saveChange(modeChange('balanced')));

  const presetSelect = /** @type {HTMLSelectElement} */ ($('fan-preset-select'));
  const btnSavePreset = $('btn-save-fan-preset');
  const btnApplyPreset = /** @type {HTMLButtonElement} */ ($('btn-apply-fan-preset'));
  const btnDeletePreset = $('btn-delete-fan-preset');

  async function loadFanPresets() {
    if (!presetSelect) return;
    try {
      const data = await api.get('/api/fans/presets');
      const presets = data.presets || {};
      const currentVal = presetSelect.value;
      presetSelect.innerHTML = `<option value="">${t('fan.select_preset', '-- Select preset --')}</option>`;
      Object.keys(presets)
        .sort()
        .forEach((name) => {
          const opt = document.createElement('option');
          opt.value = name;
          opt.textContent = name;
          presetSelect.appendChild(opt);
        });
      if (presets[currentVal]) {
        presetSelect.value = currentVal;
      }
      updatePresetButtons();
    } catch (e) {
      console.warn('Failed to load fan presets', e);
    }
  }

  let _fanPresetsDom = null;
  function bindFanPresetModals() {
    const sm = document.getElementById('fan-preset-modal-overlay');
    const ni = /** @type {HTMLInputElement | null} */ (document.getElementById('fan-preset-name-input'));
    const dm = document.getElementById('fan-preset-delete-overlay');
    if (sm && !sm.dataset.kbFanPresetBound) {
      sm.dataset.kbFanPresetBound = '1';
      sm.addEventListener('click', (e) => {
        if (/** @type {HTMLElement} */ (e.target).closest('#fan-preset-submit-btn')) {
          handleSavePreset();
        } else if (
          /** @type {HTMLElement} */ (e.target).closest('#fan-preset-cancel-btn') ||
          /** @type {HTMLElement} */ (e.target).closest('#fan-preset-close-btn') ||
          (!(typeof HTMLDialogElement !== 'undefined' && sm instanceof HTMLDialogElement) && e.target === sm)
        ) {
          closeSavePresetModal();
        }
      });
    }
    if (ni && !ni.dataset.kbFanPresetBound) {
      ni.dataset.kbFanPresetBound = '1';
      ni.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          handleSavePreset();
        } else if (e.key === 'Escape') {
          closeSavePresetModal();
        }
      });
      ni.addEventListener('input', () => {
        ni.dataset.tone = 'plain';
      });
    }
    if (dm && !dm.dataset.kbFanPresetBound) {
      dm.dataset.kbFanPresetBound = '1';
      dm.addEventListener('click', (e) => {
        if (/** @type {HTMLElement} */ (e.target).closest('#fan-delete-confirm-btn')) {
          handleDeletePreset();
        } else if (
          /** @type {HTMLElement} */ (e.target).closest('#fan-delete-cancel-btn') ||
          /** @type {HTMLElement} */ (e.target).closest('#fan-delete-close-btn') ||
          (!(typeof HTMLDialogElement !== 'undefined' && dm instanceof HTMLDialogElement) && e.target === dm)
        ) {
          closeDeletePresetModal();
        }
      });
    }
  }

  let _kbDialog = null;
  let _kbDialogMod = null;
  function loadKbDialog() {
    if (_kbDialog) return Promise.resolve(_kbDialog);
    _kbDialogMod ||= import('./kb-dialog.js').then(
      (m) => {
        _kbDialog = m;
        return m;
      },
      (err) => {
        _kbDialogMod = null;
        throw err;
      }
    );
    return _kbDialogMod;
  }

  function ensureFanPresetsDom() {
    if (document.getElementById('fan-preset-modal-overlay')) {
      bindFanPresetModals();
      return loadKbDialog().then(() => {});
    }
    _fanPresetsDom ||= import('../windows/fan-presets.html?raw').then(
      ({ default: markup }) => markup,
      (err) => {
        _fanPresetsDom = null;
        throw err;
      }
    );
    return Promise.all([_fanPresetsDom, loadKbDialog()]).then(([markup]) => {
      if (!document.getElementById('fan-preset-modal-overlay')) {
        const slot = document.getElementById('fan-presets-slot');
        if (slot) slot.insertAdjacentHTML('beforebegin', markup);
        else document.body.insertAdjacentHTML('beforeend', markup);
        slot?.remove();
        applyTranslations(document.getElementById('fan-preset-modal-overlay') || document);
        applyTranslations(document.getElementById('fan-preset-delete-overlay') || document);
      }
      bindFanPresetModals();
    });
  }

  bindFanPresetModals();

  /** @type {WeakMap<Element, HTMLElement>} */
  const presetOpeners = new WeakMap();

  /** @param {HTMLElement | null} opener */
  function restoreFocus(opener) {
    if (opener && opener.isConnected && typeof opener.focus === 'function') {
      queueMicrotask(() => {
        try {
          opener.focus({ preventScroll: true });
        } catch {
          opener.focus();
        }
      });
    }
  }

  function openSavePresetModal() {
    const opener =
      document.activeElement instanceof HTMLElement && document.activeElement !== document.body
        ? document.activeElement
        : null;
    const saveModal = /** @type {any} */ (document.getElementById('fan-preset-modal-overlay'));
    if (!saveModal) {
      ensureFanPresetsDom()
        .then(() => {
          if (opener && opener.isConnected && document.activeElement === document.body) opener.focus();
          openSavePresetModal();
        })
        .catch(() => {});
      return;
    }
    const nameInput = /** @type {HTMLInputElement | null} */ (document.getElementById('fan-preset-name-input'));
    if (nameInput) {
      nameInput.value = '';
      nameInput.dataset.tone = 'plain';
    }
    if (opener) presetOpeners.set(saveModal, opener);
    saveModal.classList.add('open');
    if (typeof HTMLDialogElement !== 'undefined' && saveModal instanceof HTMLDialogElement) {
      const openWith = (m) => {
        if (!saveModal.classList.contains('open')) return;
        m.openCanvasDialog(saveModal, {
          onClose: () => {
            saveModal.classList.remove('open');
            const prev = presetOpeners.get(saveModal) || null;
            presetOpeners.delete(saveModal);
            restoreFocus(prev);
          },
        });
        setTimeout(() => {
          if (saveModal.classList.contains('open') && nameInput) nameInput.focus();
        }, 60);
      };
      if (_kbDialog) openWith(_kbDialog);
      else
        loadKbDialog()
          .then(openWith)
          .catch(() => {});
    } else {
      saveModal.style.display = 'flex';
      setTimeout(() => {
        if (nameInput) nameInput.focus();
      }, 60);
    }
  }

  function closeSavePresetModal() {
    const saveModal = /** @type {any} */ (document.getElementById('fan-preset-modal-overlay'));
    if (!saveModal) return;
    saveModal.classList.remove('open');
    const prev = presetOpeners.get(saveModal) || null;
    presetOpeners.delete(saveModal);
    if (typeof HTMLDialogElement !== 'undefined' && saveModal instanceof HTMLDialogElement) {
      if (_kbDialog) {
        _kbDialog.closeCanvasDialog(saveModal);
      } else if (typeof saveModal.close === 'function' && saveModal.open) {
        saveModal.close();
      } else {
        saveModal.removeAttribute('open');
      }
      restoreFocus(prev);
    } else {
      saveModal.style.display = 'none';
      restoreFocus(prev);
    }
  }

  async function handleSavePreset() {
    const inputEl = /** @type {HTMLInputElement} */ (document.getElementById('fan-preset-name-input'));
    const cleanName = (inputEl ? inputEl.value : '').trim();
    if (!cleanName) {
      if (inputEl) {
        inputEl.focus();
        inputEl.dataset.tone = 'crit';
      }
      return;
    }
    try {
      const pts =
        state.curvePoints && state.curvePoints.length >= 2
          ? state.curvePoints
          : expandTo6Points([
              [30, 32],
              [37, 32],
              [50, 100],
              [60, 100],
            ]);
      await api.post('/api/fans/presets', {
        name: cleanName,
        curve_points: pts,
      });
      closeSavePresetModal();
      await loadFanPresets();
      if (presetSelect) presetSelect.value = cleanName;
      updatePresetButtons();
      KibotoEventBus.emit('toast', {
        message: t('fan.preset_saved', 'Preset "{name}" saved', { name: cleanName }),
        type: 'success',
      });
    } catch (e) {
      KibotoEventBus.emit('toast', {
        message: t('fan.preset_save_failed', 'Failed to save preset: {error}', { error: e.message || e }),
        type: 'error',
      });
    }
  }

  function openDeletePresetModal(name) {
    const opener =
      document.activeElement instanceof HTMLElement && document.activeElement !== document.body
        ? document.activeElement
        : null;
    const deleteModal = /** @type {any} */ (document.getElementById('fan-preset-delete-overlay'));
    if (!deleteModal) {
      ensureFanPresetsDom()
        .then(() => {
          if (opener && opener.isConnected && document.activeElement === document.body) opener.focus();
          openDeletePresetModal(name);
        })
        .catch(() => {});
      return;
    }
    deleteModal._targetPreset = name;
    if (opener) presetOpeners.set(deleteModal, opener);
    const targetEl = document.getElementById('fan-delete-preset-target');
    if (targetEl) targetEl.textContent = `"${name}"`;
    deleteModal.classList.add('open');
    if (typeof HTMLDialogElement !== 'undefined' && deleteModal instanceof HTMLDialogElement) {
      const openWith = (m) => {
        if (!deleteModal.classList.contains('open')) return;
        m.openCanvasDialog(deleteModal, {
          onClose: () => {
            deleteModal.classList.remove('open');
            deleteModal._targetPreset = null;
            const prev = presetOpeners.get(deleteModal) || null;
            presetOpeners.delete(deleteModal);
            restoreFocus(prev);
          },
        });
      };
      if (_kbDialog) openWith(_kbDialog);
      else
        loadKbDialog()
          .then(openWith)
          .catch(() => {});
    } else {
      deleteModal.style.display = 'flex';
    }
  }

  function closeDeletePresetModal() {
    const deleteModal = /** @type {any} */ (document.getElementById('fan-preset-delete-overlay'));
    if (!deleteModal) return;
    deleteModal.classList.remove('open');
    deleteModal._targetPreset = null;
    const prev = presetOpeners.get(deleteModal) || null;
    presetOpeners.delete(deleteModal);
    if (typeof HTMLDialogElement !== 'undefined' && deleteModal instanceof HTMLDialogElement) {
      if (_kbDialog) {
        _kbDialog.closeCanvasDialog(deleteModal);
      } else if (typeof deleteModal.close === 'function' && deleteModal.open) {
        deleteModal.close();
      } else {
        deleteModal.removeAttribute('open');
      }
      restoreFocus(prev);
    } else {
      deleteModal.style.display = 'none';
      restoreFocus(prev);
    }
  }

  async function handleDeletePreset() {
    const deleteModal = /** @type {any} */ (document.getElementById('fan-preset-delete-overlay'));
    const name = deleteModal ? deleteModal._targetPreset : null;
    if (!name) return;
    try {
      await api.delete(`/api/fans/presets/${encodeURIComponent(name)}`);
      closeDeletePresetModal();
      await loadFanPresets();
      updatePresetButtons();
      KibotoEventBus.emit('toast', {
        message: t('fan.preset_deleted', 'Preset "{name}" deleted', { name }),
        type: 'info',
      });
    } catch (e) {
      KibotoEventBus.emit('toast', {
        message: t('fan.preset_delete_failed', 'Failed to delete preset: {error}', { error: e.message || e }),
        type: 'error',
      });
    }
  }

  function updatePresetButtons() {
    const hasVal = !!(presetSelect && presetSelect.value);
    if (btnApplyPreset) btnApplyPreset.disabled = !hasVal;
    if (btnDeletePreset) btnDeletePreset.style.display = hasVal ? 'inline-flex' : 'none';
  }

  if (presetSelect) {
    presetSelect.addEventListener('change', updatePresetButtons);
  }

  if (btnSavePreset) {
    btnSavePreset.addEventListener('click', openSavePresetModal);
  }

  if (btnApplyPreset) {
    btnApplyPreset.addEventListener('click', async () => {
      const name = presetSelect ? presetSelect.value : '';
      if (!name) return;
      try {
        const res = await api.post(`/api/fans/presets/${encodeURIComponent(name)}/apply`);
        if (res && res.fan_config) {
          if (res.fan_config.curve_points) {
            state.setCurvePoints(res.fan_config.curve_points);
            renderCurveLines();
          }
          updateFanUiState(res.fan_config.profile || 'auto', res.fan_config.manual_pct);
        }
        KibotoEventBus.emit('toast', {
          message: t('fan.preset_applied', 'Preset "{name}" applied', { name }),
          type: 'success',
        });
      } catch (e) {
        KibotoEventBus.emit('toast', {
          message: t('fan.preset_apply_failed', 'Failed to apply preset: {error}', { error: e.message || e }),
          type: 'error',
        });
      }
    });
  }

  if (btnDeletePreset) {
    btnDeletePreset.addEventListener('click', () => {
      const name = presetSelect ? presetSelect.value : '';
      if (!name) return;
      openDeletePresetModal(name);
    });
  }

  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if (document.getElementById('fan-preset-modal-overlay')?.classList.contains('open')) {
        closeSavePresetModal();
      }
      if (document.getElementById('fan-preset-delete-overlay')?.classList.contains('open')) {
        closeDeletePresetModal();
      }
    }
  });

  window.openSavePresetModal = openSavePresetModal;
  window.closeSavePresetModal = closeSavePresetModal;
  window.openDeletePresetModal = openDeletePresetModal;
  window.closeDeletePresetModal = closeDeletePresetModal;

  whenReadable(loadFanPresets);
  window.addEventListener('kiboto:lang-changed', () => {
    if (state.isLcdDirect || mayUse(HARDWARE_READ)) loadFanPresets();
  });
  initAcousticCalibration();
  setTimeout(renderCurveLines, 400);
}

export function initAcousticCalibration() {
  const btnStart = /** @type {HTMLButtonElement} */ ($('btn-start-acoustic-sweep'));
  const btnStop = /** @type {HTMLButtonElement} */ ($('btn-stop-acoustic-sweep'));
  const badge = $('acoustic-sweep-badge');
  const statusEl = $('acoustic-sweep-status');
  const stepEl = $('acoustic-current-step');
  const progressWrap = $('acoustic-progress-bar-wrap');
  const progressBar = $('acoustic-progress-bar');
  const rpmPath = $('acoustic-rpm-path');
  const pointsG = $('acoustic-chart-points');
  const summaryEl = $('acoustic-results-summary');

  if (!btnStart || !btnStop) return;

  let pollInterval = null;
  let wasRunning = false;

  function renderAcousticResults(data) {
    if (!data) return;
    const results = data.results || [];

    if (results.length > 0 && rpmPath && pointsG) {
      let d = '';
      let pointsHtml = '';
      let hasResonance = false;

      results.forEach((item, idx) => {
        const pwmClamped = Math.max(58, Math.min(183, item.pwm || 58));
        const x = 25 + ((pwmClamped - 58) / (183 - 58)) * 250;
        const rpmClamped = Math.max(0, Math.min(2200, item.rpm_avg || 0));
        const y = 65 - (rpmClamped / 2000) * 50;
        const yClamped = Math.max(15, Math.min(65, y));

        if (idx === 0) {
          d += `M ${x.toFixed(1)} ${yClamped.toFixed(1)}`;
        } else {
          d += ` L ${x.toFixed(1)} ${yClamped.toFixed(1)}`;
        }

        const isRes = !!item.resonance_detected;
        if (isRes) hasResonance = true;
        const color = isRes ? '#f43f5e' : 'var(--accent, #4fd8c4)';
        pointsHtml += `<circle cx="${x.toFixed(1)}" cy="${yClamped.toFixed(1)}" r="3" fill="${color}" stroke="#0e1c1e" class="fan-pt" stroke-width="1.5"><title>PWM: ${item.pwm} (${item.pct}%), RPM: ${item.rpm_avg || 0}${isRes ? ' [Resonance!]' : ''}</title></circle>`;
      });

      rpmPath.setAttribute('d', d);
      pointsG.innerHTML = pointsHtml;

      if (summaryEl) {
        if (hasResonance) {
          summaryEl.innerHTML = `<span style="color:var(--lt-t-f43f5eff, #f43f5e); font-weight:600;">⚠️ ${t('fan.resonance', 'Chassis resonance detected at some PWM steps. Consider adjusting the curve around these speeds.')}</span>`;
        } else if (data.completed_at) {
          summaryEl.innerHTML = `<span style="color:var(--lt-t-22c55eff, #22c55e); font-weight:600;">✓ ${t('fan.linear', 'Smooth across the whole 58–183 PWM range. No chassis resonance found.')}</span>`;
        }
      }
    }

    if (data.running) {
      wasRunning = true;
      btnStart.style.display = 'none';
      btnStop.style.display = 'inline-flex';
      btnStart.disabled = false;
      if (progressWrap) progressWrap.style.display = 'block';
      if (progressBar) progressBar.style.width = `${data.progress_pct || 0}%`;
      if (badge) {
        badge.textContent = t('fan.sweep_running', 'Running');
        badge.dataset.tone = 'plain';
      }
      if (statusEl) statusEl.textContent = t('settings.sweep_running', 'Sweep running…');
      if (stepEl)
        stepEl.textContent = t('fan.step', 'Step {step}/{total} ({pwm} PWM)', {
          step: data.step || 0,
          total: data.total_steps || 0,
          pwm: data.current_pwm || 58,
        });
    } else {
      btnStart.style.display = 'inline-flex';
      btnStop.style.display = 'none';
      btnStop.disabled = false;
      if (progressWrap) progressWrap.style.display = 'none';
      if (badge) {
        if (data.completed_at) {
          badge.textContent = t('fan.complete', 'Done');
          badge.dataset.tone = 'ok';
        } else {
          badge.textContent = t('fan.ready', 'Ready');
          badge.dataset.tone = 'ok';
        }
      }
      if (statusEl) {
        statusEl.textContent = data.completed_at
          ? t('settings.sweep_complete', 'Calibration complete')
          : t('fan.idle', 'Idle');
      }
      if (stepEl && data.completed_at) {
        stepEl.textContent = t('fan.steps', '{count, plural, one {# Step Analyzed} other {# Steps Analyzed}}', {
          count: data.results?.length || 0,
        });
      }
      if (wasRunning && data.completed_at) {
        wasRunning = false;
        showToast(t('settings.sweep_complete', 'Calibration complete'), 'success');
      }
    }
  }

  function startPolling() {
    if (pollInterval) clearInterval(pollInterval);
    const tick = async () => {
      try {
        const res = await api.get('/api/fans/calibrate/acoustic');
        renderAcousticResults(res);
        if (!res || !res.running) {
          clearInterval(pollInterval);
          pollInterval = null;
        }
      } catch (err) {
        console.warn('Acoustic sweep poll error:', err);
      }
    };
    pollInterval = setInterval(tick, 1000);
  }

  async function checkInitialStatus() {
    try {
      const res = await api.get('/api/fans/calibrate/acoustic');
      renderAcousticResults(res);
      if (res && res.running) {
        startPolling();
      }
    } catch (_) {}
  }

  btnStart.addEventListener('click', async () => {
    try {
      btnStart.disabled = true;
      // Immediate optimistic feedback so user gets instant visual confirmation
      renderAcousticResults({
        running: true,
        step: 1,
        total_steps: 6,
        current_pwm: 58,
        progress_pct: 0,
        results: [],
      });
      showToast(t('settings.sweep_running', 'Acoustic calibration started'), 'info');

      const res = await api.post('/api/fans/calibrate/acoustic', { step_duration: 3.0, pwm_step: 25 });
      if (res && (res.status || res.running)) {
        renderAcousticResults(res.status || res);
      }
      startPolling();
    } catch (e) {
      showToast(
        t('toast.failed_to_start_acoustic_sweep', 'Failed to start acoustic sweep: {message}', {
          message: e.message || e,
        }),
        'error'
      );
      renderAcousticResults({ running: false, completed_at: null, results: [] });
    } finally {
      btnStart.disabled = false;
    }
  });

  btnStop.addEventListener('click', async () => {
    try {
      btnStop.disabled = true;
      if (pollInterval) {
        clearInterval(pollInterval);
        pollInterval = null;
      }
      await api.post('/api/fans/calibrate/acoustic/stop');
      const res = await api.get('/api/fans/calibrate/acoustic');
      renderAcousticResults(res || { running: false, completed_at: null });
      showToast(t('settings.sweep_stopped', 'Acoustic calibration sweep stopped'), 'warn');
    } catch (e) {
      showToast(
        t('toast.failed_to_stop_acoustic_sweep', 'Failed to stop acoustic sweep: {message}', {
          message: e.message || e,
        }),
        'error'
      );
    } finally {
      btnStop.disabled = false;
    }
  });

  whenReadable(checkInitialStatus);
}
