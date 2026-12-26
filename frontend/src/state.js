/**
 * Kiboto Reactive State Store
 * Centralizes UI configuration, hardware telemetry caches, and layout preferences.
 */
import { KibotoEventBus } from './event-bus.js';
import { loadLook } from './look.js';

/** The front screen's theme saved on this device; the removed Yak theme becomes the default. */
function _lcdTheme() {
  try {
    localStorage.removeItem('kiboto_yak'); // the removed hidden desktop theme's own mark
    const saved = localStorage.getItem('lcd_theme');
    return saved && saved !== 'yak' ? saved : 'cyber';
  } catch {
    return 'cyber';
  }
}

export const defaultDashOrder = [
  'metric-storage',
  'metric-cpu',
  'metric-mem',
  'metric-fans',
  'metric-net',
  'metric-disks',
];

export const defaultVis = {
  'metric-storage': true,
  'metric-cpu': true,
  'metric-mem': true,
  'metric-fans': true,
  'metric-net': true,
  'metric-disks': true,
};

export const defaultSizes = {
  'metric-storage': 'normal',
  'metric-cpu': 'normal',
  'metric-mem': 'normal',
  'metric-fans': 'normal',
  'metric-net': 'normal',
  'metric-disks': 'normal',
};

export const ZOOM_PROFILES = [0.75, 0.85, 1.0, 1.15, 1.25, 1.5];

export function fastEqual(a, b) {
  if (a === b) return true;
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object') return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  if (Array.isArray(a)) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) {
      if (!fastEqual(a[i], b[i])) return false;
    }
    return true;
  }
  const keysA = Object.keys(a);
  const keysB = Object.keys(b);
  if (keysA.length !== keysB.length) return false;
  for (let i = 0; i < keysA.length; i++) {
    const k = keysA[i];
    if (!(k in b) || !fastEqual(a[k], b[k])) return false;
  }
  return true;
}

// The server sends container CPU/RAM/network changes as a compact `docker_tel`
// map ({ id: { field: value } }) instead of the full list (backend/services/stats_delta.py).
// Fold it into the container list we already hold; only changed containers get new objects.
// Append live cpu_pct/mem_pct ticks to rolling sparkline arrays locally so the wire stays small.
export const DOCKER_HISTORY_CAP = 30;
export function mergeDockerTelemetry(s, current) {
  if (!s || !s.docker_tel) return s;
  const { docker_tel: tel, ...rest } = s;
  const base = Array.isArray(rest.docker)
    ? rest.docker
    : current && Array.isArray(current.docker)
      ? current.docker
      : null;
  if (base) {
    rest.docker = base.map((c) => {
      if (!c || !tel[c.id]) return c;
      const patch = tel[c.id];
      const next = { ...c, ...patch };
      if (Array.isArray(c.cpu_history) && typeof patch.cpu_pct === 'number') {
        next.cpu_history = [...c.cpu_history, patch.cpu_pct].slice(-DOCKER_HISTORY_CAP);
      }
      if (Array.isArray(c.mem_history) && typeof patch.mem_pct === 'number') {
        next.mem_history = [...c.mem_history, patch.mem_pct].slice(-DOCKER_HISTORY_CAP);
      }
      return next;
    });
  }
  return rest;
}

// Compact disk telemetry updates arrive as `disks_tel` ({ dev: { field: value } }) on SSE v2.
// Fold them into the held disk list; only disks whose live fields moved get new objects.
export function mergeDiskTelemetry(s, current) {
  if (!s || !s.disks_tel) return s;
  const { disks_tel: tel, ...rest } = s;
  const base = Array.isArray(rest.disks) ? rest.disks : current && Array.isArray(current.disks) ? current.disks : null;
  if (base) rest.disks = base.map((d) => (d && d.dev && tel[d.dev] ? { ...d, ...tel[d.dev] } : d));
  return rest;
}

// High-churn nested stat objects arrive as partial dicts on SSE v2 deltas (only changed keys).
// Shallow-merge them into the held dict on deltas, while replacing wholesale on full snapshots.
export const NESTED_MERGE_KEYS = ['cpu', 'mem', 'net', 'fan_control', 'gpu', 'npu', 'ups', 'system', 'docker_state'];

function isPlainObject(v) {
  return v !== null && typeof v === 'object' && !Array.isArray(v);
}

function isFullStatsSnapshot(s) {
  return Boolean(s && 'name' in s && 'status' in s && ('hardware' in s || 'peripherals' in s || 'chassis' in s));
}

function mergeNetInterfacesTelemetry(mergedNet, incoming, existing) {
  if (!('interfaces_tel' in mergedNet)) return mergedNet;
  const { interfaces_tel: tel, ...netRest } = mergedNet;
  if (!isPlainObject(tel)) return netRest;
  const base = incoming.interfaces !== undefined ? incoming.interfaces : existing.interfaces;
  if (Array.isArray(base)) {
    netRest.interfaces = base.map((iface) => {
      const k = iface && (iface.name || iface.iface);
      return k && isPlainObject(tel[k]) ? { ...iface, ...tel[k] } : iface;
    });
  } else if (isPlainObject(base)) {
    const nextIfaces = { ...base };
    for (const [k, patch] of Object.entries(tel)) {
      if (isPlainObject(nextIfaces[k]) && isPlainObject(patch)) {
        nextIfaces[k] = { ...nextIfaces[k], ...patch };
      }
    }
    netRest.interfaces = nextIfaces;
  }
  return netRest;
}

export function mergeNestedStats(s, current) {
  if (!s || !current || isFullStatsSnapshot(s)) return s;
  let copy = null;
  for (const key of NESTED_MERGE_KEYS) {
    const incoming = s[key];
    const existing = current[key];
    if (isPlainObject(incoming) && isPlainObject(existing)) {
      if (!copy) copy = { ...s };
      const merged = { ...existing, ...incoming };
      copy[key] = key === 'net' ? mergeNetInterfacesTelemetry(merged, incoming, existing) : merged;
    }
  }
  return copy || s;
}

// New and changed event-log entries arrive as `events_new` (SET-13); fold them into the list by
// id, the most recently seen first, as the server keeps it.
export const EVENTS_KEPT = 100;
export function mergeNewEvents(s, current) {
  if (!s || !Array.isArray(s.events_new)) return s;
  const { events_new: fresh, ...rest } = s;
  const base = Array.isArray(rest.events)
    ? rest.events
    : current && Array.isArray(current.events)
      ? current.events
      : [];
  const ids = new Set(fresh.map((e) => e.id));
  const seen = (e) => e.last_ts || e.ts || 0;
  rest.events = [...fresh, ...base.filter((e) => !ids.has(e.id))]
    .sort((a, b) => seen(b) - seen(a) || (b.id || 0) - (a.id || 0))
    .slice(0, EVENTS_KEPT);
  return rest;
}

export const state = {
  isLcdDirect:
    typeof window !== 'undefined' &&
    (window.location.search.includes('mode=lcd') ||
      (typeof document !== 'undefined' && document.body && document.body.classList.contains('lcd-direct'))),
  isVmConsoleDirect:
    typeof window !== 'undefined' &&
    (window.location.search.includes('mode=vm-console') ||
      (typeof document !== 'undefined' && document.body && document.body.classList.contains('vm-console-direct'))),
  // APP-B: the person's look (look.js)
  desktopTheme: loadLook().theme,
  desktopCustomAccent: loadLook().accent,
  lcdTheme: _lcdTheme(),
  lcdCustomAccent: (typeof localStorage !== 'undefined' && localStorage.getItem('lcd_custom_accent')) || '',
  lcdTextClarity: typeof localStorage !== 'undefined' ? localStorage.getItem('lcd_text_clarity') !== 'false' : true,

  // Compatibility accessors
  get currentTheme() {
    return this.desktopTheme;
  },
  set currentTheme(v) {
    this.desktopTheme = v;
  },
  get customAccentColor() {
    return this.desktopCustomAccent;
  },
  set customAccentColor(v) {
    this.desktopCustomAccent = v;
  },
  get textClarity() {
    return this.lcdTextClarity;
  },
  set textClarity(v) {
    this.lcdTextClarity = v;
  },

  clockFormat: '24',
  currentTimezone: 'America/New_York',
  screenLayoutStyle: (typeof localStorage !== 'undefined' && localStorage.getItem('screen_layout_style')) || 'classic',
  latestStats: null,
  activeLayoutVersion: 0,
  dashOrder: [...defaultDashOrder],
  dashVis: { ...defaultVis },
  dashSizes: { ...defaultSizes },
  isLayoutLocked: localStorage.getItem('lcd_dash_cards_locked') !== 'false',
  currentZoomIdx: 2,
  selectedZoneFilter: 'all',
  curvePoints: [
    [30, 0],
    [36, 32],
    [42, 48],
    [48, 65],
    [54, 85],
    [60, 100],
  ],
  lastCurveSaveTime: 0,
  copyToastMinimized: false,

  setStats(s) {
    if (!s) return false;
    s = mergeNestedStats(
      mergeDiskTelemetry(mergeNewEvents(mergeDockerTelemetry(s, this.latestStats), this.latestStats), this.latestStats),
      this.latestStats
    );
    if (!this.latestStats) {
      this.latestStats = s;
      KibotoEventBus.emit('stats:updated', this.latestStats);
      return true;
    }

    // Fast diff metrics without heap JSON allocations to prevent unnecessary UI renders
    let changed = false;
    for (const key of Object.keys(s)) {
      const newVal = s[key];
      const oldVal = this.latestStats[key];
      if (newVal !== oldVal) {
        if (typeof newVal === 'object' && newVal !== null && typeof oldVal === 'object' && oldVal !== null) {
          if (!fastEqual(newVal, oldVal)) {
            changed = true;
            break;
          }
        } else {
          changed = true;
          break;
        }
      }
    }

    if (!changed) return false;

    this.latestStats = { ...this.latestStats, ...s };
    KibotoEventBus.emit('stats:updated', this.latestStats);
    return true;
  },

  setDesktopTheme(theme, customAccent = null) {
    this.desktopTheme = theme;
    // the look itself is saved by look.js; desktop_theme and desktop_custom_accent, saved before
    // APP-B, are left as they were so an older cached page keeps working
    if (customAccent !== null) {
      this.desktopCustomAccent = customAccent;
    }
    KibotoEventBus.emit('desktop_theme:changed', {
      theme: this.desktopTheme,
      accent: this.desktopCustomAccent,
    });
    KibotoEventBus.emit('theme:changed', {
      theme: this.desktopTheme,
      accent: this.desktopCustomAccent,
    });
  },

  setLcdTheme(theme, customAccent = null, textClarity = null) {
    this.lcdTheme = theme;
    if (typeof localStorage !== 'undefined') localStorage.setItem('lcd_theme', theme);
    if (customAccent !== null) {
      this.lcdCustomAccent = customAccent;
      if (typeof localStorage !== 'undefined') localStorage.setItem('lcd_custom_accent', customAccent);
    }
    if (textClarity !== null) {
      this.lcdTextClarity = Boolean(textClarity);
      if (typeof localStorage !== 'undefined')
        localStorage.setItem('lcd_text_clarity', this.lcdTextClarity ? 'true' : 'false');
    }
    KibotoEventBus.emit('lcd_theme:changed', {
      theme: this.lcdTheme,
      accent: this.lcdCustomAccent,
      textClarity: this.lcdTextClarity,
    });
  },

  setTheme(theme, customAccent = null, textClarity = null) {
    this.setDesktopTheme(theme, customAccent);
    if (textClarity !== null) {
      this.setLcdTheme(theme, customAccent, textClarity);
    }
  },

  setLayout(order, vis, sizes, version = null) {
    if (order) this.dashOrder = [...order];
    if (vis) this.dashVis = { ...vis };
    if (sizes) this.dashSizes = { ...sizes };
    if (version !== null) this.activeLayoutVersion = version;
    KibotoEventBus.emit('layout:updated', {
      order: this.dashOrder,
      vis: this.dashVis,
      sizes: this.dashSizes,
      version: this.activeLayoutVersion,
    });
  },

  setCurvePoints(points, updateTimestamp = false) {
    this.curvePoints = points;
    if (updateTimestamp) {
      this.lastCurveSaveTime = Date.now();
    }
    KibotoEventBus.emit('curve:updated', this.curvePoints);
  },

  setZoneFilter(filter) {
    this.selectedZoneFilter = filter;
    KibotoEventBus.emit('zone_filter:changed', filter);
  },

  setZoomIdx(idx) {
    if (idx >= 0 && idx < ZOOM_PROFILES.length) {
      this.currentZoomIdx = idx;
      KibotoEventBus.emit('zoom:changed', ZOOM_PROFILES[idx]);
    }
  },
};

export default state;

KibotoEventBus?.setLcdDirectCheck?.(() => Boolean(state.isLcdDirect));
