import { ensureManagementDom, onManagementDom } from '../management-dom.js';
import { KibotoEventBus } from '../event-bus.js';
import { canOpen, currentUser } from '../route-access.js';
import { state } from '../state.js';
import { showDangerConfirm, showToast } from '../toast.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';

/** The network card's port: the server says "combined" when it adds up every physical port. */
const POOL_STATES = {
  STARTED: ['w.pool_running', 'Running'],
  STOPPED: ['w.pool_stopped', 'Stopped'],
  STANDALONE: ['w.pool_online', 'Online'], // not an Unraid array: the pool is simply there
};
/** The storage card's state: Unraid's array states in words; another state is shown as reported. */
export function poolStateWord(state) {
  const known = POOL_STATES[state || 'STANDALONE'];
  return known ? t(known[0], known[1]) : state;
}

function openMonitorFromWidget(tab) {
  const u = currentUser();
  if (u && !canOpen('monitor', u)) return;
  KibotoEventBus.emit('app:open', { id: 'monitor', arg: { tab } });
}

export const ifaceWord = (iface) => (iface === 'combined' ? t('w.net_all_ports', 'All ports') : iface);
import { api } from '../api.js';
import { makeDraggable } from './dock.js';
import { resolveZone, savePersonZone } from '../time-zone-prefs.js';

import { currentLocale, formatDate, formatNumber, setClockPrefs } from '../format.js';
import { zoneCatalog } from '../time-zones.js';
import {
  WIDGET_NAMES,
  getWidgetKeyFromElement,
  getWidgetDisplayName,
  placeWidgets,
  widgetDomId,
} from './widget-names.js';
const STORAGE_KEY = 'kiboto_widgets_config'; // gitleaks:allow (a storage key name)
const WEATHER_CACHE_KEY = 'kiboto_weather_cache';

const DEFAULT_CONFIG = {
  enabled: true,
  position: 'pos-top-right',
  opacity: 'glass-standard',
  scale: 'scale-normal',
  order: [
    'clock',
    'ai_accelerator',
    'weather',
    'calendar',
    'system',
    'network',
    'storage',
    'uptime',
    'drive_temp',
    'net_dial',
    'ups_gauge',
    'vms',
  ],
  widgets: {
    clock: true,
    ai_accelerator: true,
    calendar: false,
    weather: true,
    system: true,
    network: true,
    storage: true,
    uptime: false,
    drive_temp: true,
    net_dial: true,
    ups_gauge: true,
    vms: false, // the virtual machines' summary (vm-widget.js): off until the person turns it on
  },
  clockFormat: '24',
  clockTimezone: 'auto',
  weatherCity: '',
  weatherLat: null,
  weatherLon: null,
  weatherCountry: '',
  weatherAuto: false,
  weatherUnit: 'c',
  calendarCountry: 'auto',
  calendarHolidays: true,
};

/**
 * The sizes each built-in widget draws well (widgets-1). Medium is the card as it always was and
 * the size of every widget nobody picked one for; small keeps its main reading, large draws it bigger.
 * The others have one size. An app's widget has the sizes its app offers.
 */
export const WIDGET_SIZES = {
  clock: ['small', 'medium', 'large'],
  ai_accelerator: ['small', 'medium'],
  weather: ['small', 'medium'],
  calendar: ['medium', 'large'],
  system: ['small', 'medium'],
  net_dial: ['small', 'medium'],
  ups_gauge: ['small', 'medium'],
};

/** The size a built-in widget is drawn at: the person's pick when the widget has that size, else medium. */
export function widgetSize(config, id) {
  const pick = config?.sizes?.[id];
  return (WIDGET_SIZES[id] || []).includes(pick) ? pick : 'medium';
}

let _config = null;
let _clockInterval = null;
let _weatherInterval = null;
let _calViewDate = new Date();
let _geoDebounceTimer = null;
let _currentSuggestions = [];
let _activeSuggestionIndex = -1;
let _holidayData = {};

// Timezone and Calendar Notes State
let _calendarEventsMap = {};
let _tempSelectedTz = 'auto';
let _tempSelectedFormat = '24';
let _tzPreviewTimer = null;
let _tzActiveRegion = 'all';
let _tzSearchQuery = '';
/** @type {ReturnType<typeof setTimeout> | null} */
let _tzSearchTimer = null;

function clearTzSearchTimer() {
  if (_tzSearchTimer !== null) {
    clearTimeout(_tzSearchTimer);
    _tzSearchTimer = null;
  }
}

function formatSpeed(bytesPerSec) {
  if (bytesPerSec === 0 || isNaN(bytesPerSec)) return '0 B/s';
  const k = 1024;
  const sizes = ['B/s', 'KB/s', 'MB/s', 'GB/s'];
  const i = Math.floor(Math.log(bytesPerSec) / Math.log(k));
  if (i < 0) return '0 B/s';
  return formatNumber(bytesPerSec / Math.pow(k, i), { maximumFractionDigits: 1 }) + ' ' + (sizes[i] || 'B/s');
}

export function loadWidgetConfig() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      _config = Object.assign({}, DEFAULT_CONFIG, parsed);
      _config.widgets = Object.assign({}, DEFAULT_CONFIG.widgets, parsed.widgets || {});
      if (Array.isArray(parsed.order) && parsed.order.length) {
        _config.order = parsed.order.slice();
        DEFAULT_CONFIG.order.forEach((id) => {
          if (!_config.order.includes(id)) _config.order.push(id);
        });
      } else {
        _config.order = [...DEFAULT_CONFIG.order];
      }
      return _config;
    }
  } catch (e) {
    console.warn('Failed to load widget config:', e);
  }
  _config = JSON.parse(JSON.stringify(DEFAULT_CONFIG));
  return _config;
}

export function saveWidgetConfig(newConfig) {
  _config = Object.assign({}, _config || DEFAULT_CONFIG, newConfig);
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(_config));
  } catch (e) {
    console.warn('Failed to persist widget config:', e);
  }
  KibotoEventBus.emit('desktop-prefs:changed'); // kept with the account too (the weather place...)
  applyWidgetConfig();
  syncWidgetSettingsUI();
  return _config;
}
window.saveWidgetConfig = saveWidgetConfig;

// the person's widgets from their account (another browser or address), after they were drawn
KibotoEventBus.on?.('desktop-prefs:applied', (d) => {
  if (!(d?.keys || []).includes(STORAGE_KEY) || !_config) return;
  loadWidgetConfig();
  applyWidgetConfig();
  syncWidgetSettingsUI();
});

// The names live in their own small file, so the desktop's right-click menu has them before
// this module loads (it loads after the first paint, PERF-9)
export { WIDGET_NAMES, getWidgetKeyFromElement, getWidgetDisplayName, placeWidgets };
window.getWidgetKeyFromElement = getWidgetKeyFromElement;
window.getWidgetDisplayName = getWidgetDisplayName;

export function removeWidget(widgetKey) {
  if (!widgetKey) return;
  const config = _config || loadWidgetConfig();
  if (widgetKey.startsWith('app-')) {
    // an app's widget (app-widgets.js): out of the person's list of them
    const el = document.getElementById(`widget-${widgetKey}`);
    saveWidgetConfig({ apps: (config.apps || []).filter((a) => `app-${a.k}` !== widgetKey) });
    const name = el?.querySelector('.widget-title')?.textContent || getWidgetDisplayName(widgetKey);
    showToast(t('widget.removed_toast', '{name} removed from desktop').replace('{name}', name), 'info');
    return;
  }
  const currentWidgets = Object.assign({}, config.widgets || {});
  currentWidgets[widgetKey] = false;
  saveWidgetConfig({ widgets: currentWidgets });
  const name = getWidgetDisplayName(widgetKey);
  const toastMsg = t('widget.removed_toast', '{name} removed from desktop').replace('{name}', name);
  showToast(toastMsg, 'info');
}
window.removeWidget = removeWidget;

export function openWidgetSettings() {
  saveWidgetConfig({ enabled: true });
  openWidgetsPane();
}
window.openWidgetSettings = openWidgetSettings;

/** Settings, Appearance, Widgets. */
function openWidgetsPane() {
  if (typeof window.openManagementSection === 'function') {
    window.openManagementSection('mgmt-sec-wallpaper', 'mgmt-pane-widgets');
  } else {
    KibotoEventBus.emit('window:open', {
      id: 'management-window',
      section: 'mgmt-sec-wallpaper',
      pane: 'mgmt-pane-widgets',
    });
  }
}

export function applyWidgetConfig() {
  const container = document.getElementById('desktop-widgets-container');
  if (!container) return;

  const config = _config || loadWidgetConfig();

  // Master visibility
  container.style.display = config.enabled ? 'flex' : 'none';

  // Position
  const targetPos = config.position || 'pos-top-right';
  ['pos-top-right', 'pos-top-left', 'pos-bottom-right', 'pos-bottom-left'].forEach((cls) => {
    if (cls !== targetPos) container.classList.remove(cls);
  });
  container.classList.add(targetPos);

  // Opacity / Glass
  const targetOpacity = config.opacity || 'glass-standard';
  ['glass-subtle', 'glass-standard', 'glass-solid'].forEach((cls) => {
    if (cls !== targetOpacity) container.classList.remove(cls);
  });
  container.classList.add(targetOpacity);

  // Scale
  const targetScale = config.scale || 'scale-normal';
  ['scale-compact', 'scale-normal', 'scale-large'].forEach((cls) => {
    if (cls !== targetScale) container.classList.remove(cls);
  });
  container.classList.add(targetScale);

  // Sub-widgets visibility
  const wClock = document.getElementById('widget-clock');
  const wAiAccel = document.getElementById('widget-ai-accelerator') || document.getElementById('widget-ai_accelerator');
  const wCalendar = document.getElementById('widget-calendar');
  const wWeather = document.getElementById('widget-weather');
  const wSystem = document.getElementById('widget-system');
  const wNetwork = document.getElementById('widget-network');
  const wStorage = document.getElementById('widget-storage');
  const wUptime = document.getElementById('widget-uptime');
  const wDriveTemp = document.getElementById('widget-drive-temp');
  const wNetDial = document.getElementById('widget-net-dial');
  const wUpsGauge = document.getElementById('widget-ups-gauge');

  if (wClock) {
    wClock.style.display = config.widgets.clock ? 'block' : 'none';
    if (!wClock.dataset.boundClick) {
      wClock.dataset.boundClick = '1';
      wClock.style.cursor = 'pointer';
      wClock.title = t('ui.click_to_change_timezone_clock', 'Click to change timezone & clock format');
      wClock.setAttribute('data-i18n-title', 'ui.click_to_change_timezone_clock');
      wClock.setAttribute('role', 'button');
      wClock.setAttribute('tabindex', '0');
      wClock.addEventListener('click', (e) => {
        if (
          /** @type {HTMLElement} */ (e.target).closest('.widget-handle') ||
          /** @type {HTMLElement} */ (e.target).closest('.widget-close') ||
          /** @type {HTMLElement} */ (e.target).closest('#w-clock-tz')
        )
          return;
        openTimezoneModal();
      });
      wClock.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          if (e.target === wClock) {
            e.preventDefault();
            openTimezoneModal();
          }
        }
      });
    }
  }
  if (wAiAccel) {
    wAiAccel.style.display = config.widgets.ai_accelerator !== false ? 'block' : 'none';
    if (!wAiAccel.dataset.boundClick) {
      wAiAccel.dataset.boundClick = '1';
      wAiAccel.style.cursor = 'pointer';
      wAiAccel.title = t('ui.click_to_open_ai_knowledge', 'Click to open AI knowledge & search');
      wAiAccel.setAttribute('data-i18n-title', 'ui.click_to_open_ai_knowledge');
      wAiAccel.setAttribute('role', 'button');
      wAiAccel.setAttribute('tabindex', '0');
      wAiAccel.addEventListener('click', (e) => {
        if (
          /** @type {HTMLElement} */ (e.target).closest('.widget-handle') ||
          /** @type {HTMLElement} */ (e.target).closest('.widget-close') ||
          /** @type {HTMLElement} */ (e.target).closest('button')
        )
          return;
        if (typeof window.openManagementWindow === 'function') {
          window.openManagementWindow('mgmt-sec-ai', 'mgmt-pane-ai-index');
        }
      });
      wAiAccel.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          if (e.target === wAiAccel) {
            e.preventDefault();
            if (typeof window.openManagementWindow === 'function') {
              window.openManagementWindow('mgmt-sec-ai', 'mgmt-pane-ai-index');
            }
          }
        }
      });
    }
  }
  if (wCalendar) {
    wCalendar.style.display = config.widgets.calendar ? 'block' : 'none';
    if (!wCalendar.dataset.boundClick) {
      wCalendar.dataset.boundClick = '1';
      wCalendar.style.cursor = 'pointer';
      wCalendar.title = t('ui.click_to_view_notes_reminders', 'Click to view notes, reminders & calendar sync');
      wCalendar.setAttribute('data-i18n-title', 'ui.click_to_view_notes_reminders');
      // a plain box a mouse may click anywhere; its title (#w-cal-open) is the one button that opens the
      // calendar, beside the month's arrows, never a button around buttons (A11-UX-21)
      wCalendar.removeAttribute('role');
      wCalendar.removeAttribute('tabindex');
      wCalendar.addEventListener('click', (e) => {
        if (
          /** @type {HTMLElement} */ (e.target).closest('.widget-handle') ||
          /** @type {HTMLElement} */ (e.target).closest('.widget-close')
        )
          return;
        if (
          /** @type {HTMLElement} */ (e.target).closest('#w-cal-prev') ||
          /** @type {HTMLElement} */ (e.target).closest('#w-cal-next') ||
          /** @type {HTMLElement} */ (e.target).closest('#w-cal-country-badge') ||
          /** @type {HTMLElement} */ (e.target).closest('#w-cal-month')
        )
          return;
        const dayCell = /** @type {HTMLElement} */ (e.target).closest('.cal-day');
        let selectedDateKey = null;
        if (dayCell && dayCell.dataset.day) {
          const day = parseInt(dayCell.dataset.day, 10);
          if (dayCell.classList.contains('cal-other-month')) {
            const year = _calViewDate.getFullYear();
            const month = _calViewDate.getMonth();
            const isPrev = day > 15;
            const targetDate = isPrev ? new Date(year, month - 1, day) : new Date(year, month + 1, day);
            selectedDateKey = toDateKey(targetDate.getFullYear(), targetDate.getMonth(), targetDate.getDate());
          } else {
            selectedDateKey = toDateKey(_calViewDate.getFullYear(), _calViewDate.getMonth(), day);
          }
        } else if (/** @type {HTMLElement} */ (e.target).closest('#w-cal-glance-bar')) {
          const glance = /** @type {HTMLElement} */ (e.target).closest('#w-cal-glance-bar');
          if (glance?.dataset?.dateKey) {
            selectedDateKey = glance.dataset.dateKey;
          }
        }
        openCalendarModal(selectedDateKey);
      });
    }
  }
  if (wWeather) {
    wWeather.style.display = config.widgets.weather ? 'block' : 'none';
    if (!wWeather.dataset.boundClick) {
      wWeather.dataset.boundClick = '1';
      wWeather.style.cursor = 'pointer';
      wWeather.title = t('ui.click_to_open_weather_widget', 'Click to open Weather & Widget Settings');
      wWeather.setAttribute('data-i18n-title', 'ui.click_to_open_weather_widget');
      wWeather.setAttribute('role', 'button');
      wWeather.setAttribute('tabindex', '0');
      wWeather.addEventListener('click', (e) => {
        if (
          /** @type {HTMLElement} */ (e.target).closest('#w-weather-temp') ||
          /** @type {HTMLElement} */ (e.target).closest('.widget-handle') ||
          /** @type {HTMLElement} */ (e.target).closest('.widget-close') ||
          /** @type {HTMLElement} */ (e.target).closest('button')
        )
          return;
        openWeatherPlace();
      });
      wWeather.addEventListener('keydown', (e) => {
        if ((e.key === 'Enter' || e.key === ' ') && e.target === wWeather) {
          e.preventDefault();
          openWeatherPlace();
        }
      });
    }
  }
  if (wSystem) {
    wSystem.style.display = config.widgets.system ? 'block' : 'none';
    if (!wSystem.dataset.boundClick) {
      wSystem.dataset.boundClick = '1';
      wSystem.style.cursor = 'pointer';
      wSystem.title = t('ui.click_to_open_dashboard_telemetry', 'Open the dashboard');
      wSystem.setAttribute('data-i18n-title', 'ui.click_to_open_dashboard_telemetry');
      wSystem.setAttribute('role', 'button');
      wSystem.setAttribute('tabindex', '0');
      wSystem.addEventListener('click', (e) => {
        if (
          /** @type {HTMLElement} */ (e.target).closest('.widget-handle') ||
          /** @type {HTMLElement} */ (e.target).closest('.widget-close') ||
          /** @type {HTMLElement} */ (e.target).closest('button')
        )
          return;
        openMonitorFromWidget('overview');
      });
      wSystem.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          if (e.target === wSystem) {
            e.preventDefault();
            openMonitorFromWidget('overview');
          }
        }
      });
    }
  }
  if (wNetwork) {
    wNetwork.style.display = config.widgets.network ? 'block' : 'none';
    if (!wNetwork.dataset.boundClick) {
      wNetwork.dataset.boundClick = '1';
      wNetwork.style.cursor = 'pointer';
      wNetwork.title = t('ui.click_to_open_network_switch', 'Click to open Network & Switch Inspector');
      wNetwork.setAttribute('data-i18n-title', 'ui.click_to_open_network_switch');
      wNetwork.setAttribute('role', 'button');
      wNetwork.setAttribute('tabindex', '0');
      wNetwork.addEventListener('click', (e) => {
        if (
          /** @type {HTMLElement} */ (e.target).closest('.widget-handle') ||
          /** @type {HTMLElement} */ (e.target).closest('.widget-close') ||
          /** @type {HTMLElement} */ (e.target).closest('button')
        )
          return;
        openMonitorFromWidget('history');
      });
      wNetwork.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          if (e.target === wNetwork) {
            e.preventDefault();
            openMonitorFromWidget('history');
          }
        }
      });
    }
  }
  if (wStorage) {
    wStorage.style.display = config.widgets.storage ? 'block' : 'none';
    if (!wStorage.dataset.boundClick) {
      wStorage.dataset.boundClick = '1';
      wStorage.style.cursor = 'pointer';
      wStorage.title = t('ui.click_to_open_storage_pool', 'Click to open Storage Pool & Array Topology');
      wStorage.setAttribute('data-i18n-title', 'ui.click_to_open_storage_pool');
      wStorage.setAttribute('role', 'button');
      wStorage.setAttribute('tabindex', '0');
      wStorage.addEventListener('click', (e) => {
        if (
          /** @type {HTMLElement} */ (e.target).closest('.widget-handle') ||
          /** @type {HTMLElement} */ (e.target).closest('.widget-close') ||
          /** @type {HTMLElement} */ (e.target).closest('button')
        )
          return;
        if (typeof window.openManagementWindow === 'function') {
          window.openManagementWindow('mgmt-sec-storage', 'mgmt-pane-storage-topo');
        }
      });
      wStorage.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          if (e.target === wStorage) {
            e.preventDefault();
            if (typeof window.openManagementWindow === 'function') {
              window.openManagementWindow('mgmt-sec-storage', 'mgmt-pane-storage-topo');
            }
          }
        }
      });
    }
  }
  if (wUptime) {
    wUptime.style.display = config.widgets.uptime ? 'block' : 'none';
    if (!wUptime.dataset.boundClick) {
      wUptime.dataset.boundClick = '1';
      wUptime.style.cursor = 'pointer';
      wUptime.title = t('ui.click_to_open_dashboard_telemetry', 'Open the dashboard');
      wUptime.setAttribute('data-i18n-title', 'ui.click_to_open_dashboard_telemetry');
      wUptime.setAttribute('role', 'button');
      wUptime.setAttribute('tabindex', '0');
      wUptime.addEventListener('click', (e) => {
        if (
          /** @type {HTMLElement} */ (e.target).closest('.widget-handle') ||
          /** @type {HTMLElement} */ (e.target).closest('.widget-close') ||
          /** @type {HTMLElement} */ (e.target).closest('button')
        )
          return;
        openMonitorFromWidget('overview');
      });
      wUptime.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          if (e.target === wUptime) {
            e.preventDefault();
            openMonitorFromWidget('overview');
          }
        }
      });
    }
  }
  if (wDriveTemp) {
    wDriveTemp.style.display = config.widgets.drive_temp !== false ? 'block' : 'none';
    if (!wDriveTemp.dataset.boundClick) {
      wDriveTemp.dataset.boundClick = '1';
      wDriveTemp.style.cursor = 'pointer';
      wDriveTemp.title = t('ui.click_to_open_storage_disks', 'Click to open storage & disks');
      wDriveTemp.setAttribute('data-i18n-title', 'ui.click_to_open_storage_disks');
      wDriveTemp.setAttribute('role', 'button');
      wDriveTemp.setAttribute('tabindex', '0');
      wDriveTemp.addEventListener('click', (e) => {
        if (
          /** @type {HTMLElement} */ (e.target).closest('.widget-handle') ||
          /** @type {HTMLElement} */ (e.target).closest('.widget-close') ||
          /** @type {HTMLElement} */ (e.target).closest('button')
        )
          return;
        openMonitorFromWidget('storage');
      });
      wDriveTemp.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          if (e.target === wDriveTemp) {
            e.preventDefault();
            openMonitorFromWidget('storage');
          }
        }
      });
    }
  }
  if (wNetDial) {
    wNetDial.style.display = config.widgets.net_dial !== false ? 'block' : 'none';
    if (!wNetDial.dataset.boundClick) {
      wNetDial.dataset.boundClick = '1';
      wNetDial.style.cursor = 'pointer';
      wNetDial.title = t('ui.click_to_open_network_cockpit', 'Click to open network cockpit');
      wNetDial.setAttribute('data-i18n-title', 'ui.click_to_open_network_cockpit');
      wNetDial.setAttribute('role', 'button');
      wNetDial.setAttribute('tabindex', '0');
      wNetDial.addEventListener('click', (e) => {
        if (
          /** @type {HTMLElement} */ (e.target).closest('.widget-handle') ||
          /** @type {HTMLElement} */ (e.target).closest('.widget-close') ||
          /** @type {HTMLElement} */ (e.target).closest('button')
        )
          return;
        openMonitorFromWidget('history');
      });
      wNetDial.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          if (e.target === wNetDial) {
            e.preventDefault();
            openMonitorFromWidget('history');
          }
        }
      });
    }
  }
  if (wUpsGauge) {
    wUpsGauge.style.display = config.widgets.ups_gauge !== false ? 'block' : 'none';
    if (!wUpsGauge.dataset.boundClick) {
      wUpsGauge.dataset.boundClick = '1';
      wUpsGauge.style.cursor = 'pointer';
      wUpsGauge.title = t('ui.click_to_open_power_battery', 'Open Power');
      wUpsGauge.setAttribute('data-i18n-title', 'ui.click_to_open_power_battery');
      wUpsGauge.setAttribute('role', 'button');
      wUpsGauge.setAttribute('tabindex', '0');
      wUpsGauge.addEventListener('click', (e) => {
        if (
          /** @type {HTMLElement} */ (e.target).closest('.widget-handle') ||
          /** @type {HTMLElement} */ (e.target).closest('.widget-close') ||
          /** @type {HTMLElement} */ (e.target).closest('button')
        )
          return;
        if (typeof window.openManagementWindow === 'function') {
          window.openManagementWindow('mgmt-sec-ups');
        }
      });
      wUpsGauge.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          if (e.target === wUpsGauge) {
            e.preventDefault();
            if (typeof window.openManagementWindow === 'function') {
              window.openManagementWindow('mgmt-sec-ups');
            }
          }
        }
      });
    }
  }

  // the size the person picked for each widget (widgets-1); boot-hints.js puts them on before the first paint
  for (const id of Object.keys(WIDGET_SIZES)) {
    const el = document.getElementById(widgetDomId(id));
    const size = widgetSize(config, id);
    el?.classList.toggle('wsz-small', size === 'small');
    el?.classList.toggle('wsz-large', size === 'large');
  }
  // the person's order, app widgets among the built-in ones; those no order names go last (widgets-1)
  placeWidgets(container, Array.isArray(config.order) && config.order.length ? config.order : DEFAULT_CONFIG.order);
  // the widgets that apps offer, sandboxed (mkt-o): their own module, only when there are some
  if (config.apps?.length || container.querySelector('.app-widget')) {
    import('./app-widgets.js').then(
      (m) => m.drawAppWidgets(config),
      () => {}
    );
  }

  // the virtual machines' summary: its own module, only for someone who turned it on (or to take it away)
  if (config.widgets.vms || document.getElementById('widget-vms')) {
    import('./vm-widget.js').then(
      (m) => m.drawVmWidget(config),
      () => {}
    );
  }

  // Safely remove early-injected style now that all classes and styles are applied
  const earlyStyle = document.getElementById('kiboto-widgets-early-style');
  if (earlyStyle && earlyStyle.parentNode) {
    earlyStyle.parentNode.removeChild(earlyStyle);
  }

  if (config.widgets.clock) updateClock();
  if (config.widgets.calendar) renderCalendar();
  if (config.widgets.weather) fetchWeather();
}

export function syncWidgetSettingsUI() {
  const config = _config || loadWidgetConfig();

  const toggleMaster = /** @type {HTMLInputElement} */ (document.getElementById('widget-toggle-master'));
  const posSelect = /** @type {HTMLSelectElement} */ (document.getElementById('widget-pos-select'));
  const opacitySelect = /** @type {HTMLSelectElement} */ (document.getElementById('widget-opacity-select'));
  const scaleSelect = /** @type {HTMLSelectElement} */ (document.getElementById('widget-scale-select'));

  const chkClock = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-clock'));
  const chkAiAccel = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-ai-accelerator'));
  const chkCalendar = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-calendar'));
  const chkWeather = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-weather'));
  const chkSystem = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-system'));
  const chkNetwork = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-network'));
  const chkStorage = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-storage'));
  const chkUptime = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-uptime'));
  const chkDriveTemp = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-drive-temp'));
  const chkNetDial = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-net-dial'));
  const chkUpsGauge = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-ups-gauge'));

  const weatherCityInput = /** @type {HTMLInputElement} */ (document.getElementById('widget-weather-city-input'));
  const weatherUnitSelect = /** @type {HTMLSelectElement} */ (document.getElementById('widget-weather-unit-select'));

  if (toggleMaster) toggleMaster.checked = !!config.enabled;
  if (posSelect) posSelect.value = config.position || 'pos-top-right';
  if (opacitySelect) opacitySelect.value = config.opacity || 'glass-standard';
  if (scaleSelect) scaleSelect.value = config.scale || 'scale-normal';

  if (chkClock) chkClock.checked = !!config.widgets.clock;
  if (chkAiAccel) chkAiAccel.checked = config.widgets.ai_accelerator !== false;
  if (chkCalendar) chkCalendar.checked = !!config.widgets.calendar;
  if (chkWeather) chkWeather.checked = !!config.widgets.weather;
  if (chkSystem) chkSystem.checked = !!config.widgets.system;
  if (chkNetwork) chkNetwork.checked = !!config.widgets.network;
  if (chkStorage) chkStorage.checked = !!config.widgets.storage;
  if (chkUptime) chkUptime.checked = !!config.widgets.uptime;
  if (chkDriveTemp) chkDriveTemp.checked = config.widgets.drive_temp !== false;
  if (chkNetDial) chkNetDial.checked = config.widgets.net_dial !== false;
  if (chkUpsGauge) chkUpsGauge.checked = config.widgets.ups_gauge !== false;
  const chkVms = /** @type {HTMLInputElement | null} */ (document.getElementById('w-cfg-vms'));
  if (chkVms) {
    chkVms.checked = !!config.widgets.vms;
    import('./vm-widget.js').then(
      (m) => m.showVmWidgetChoice(document),
      () => {}
    );
  }

  if (weatherCityInput && document.activeElement !== weatherCityInput) {
    weatherCityInput.value = config.weatherCity || '';
  }
  if (weatherUnitSelect) weatherUnitSelect.value = config.weatherUnit || 'c';

  const calCountrySelect = /** @type {HTMLSelectElement} */ (document.getElementById('widget-calendar-country-select'));
  const calHolidayToggle = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-holiday-toggle'));
  if (calCountrySelect) calCountrySelect.value = config.calendarCountry || 'auto';
  if (calHolidayToggle) calHolidayToggle.checked = config.calendarHolidays !== false;

  // the rows in the order of the desktop's cards, each with the size picked
  const list = document.getElementById('widget-sortable-list');
  if (!list) return;
  placeWidgets(list, config.order);
  list.querySelectorAll('.widget-size-select').forEach((el) => {
    const select = /** @type {HTMLSelectElement} */ (el);
    const id = select.dataset.sizeFor || '';
    const sizes = rowSizes(/** @type {HTMLElement} */ (select.closest('.widget-sortable-item')));
    select.value = sizes.includes(config.sizes?.[id]) ? config.sizes[id] : rowDefaultSize(id, sizes);
  });
  refreshWidgetMoveButtons(list);
  import('./app-widgets.js').then(
    (m) => m.renderAppWidgetPicker(document, config, saveWidgetConfig, (l) => addWidgetMoveButtons(l, saveOrder)),
    () => {}
  );
}

const saveOrder = (order) => saveWidgetConfig({ order });

/** The sizes a Settings row's widget offers: a built-in one's from WIDGET_SIZES, an app's from its row. */
function rowSizes(row) {
  const id = row?.dataset.widgetId || '';
  if (id.startsWith('app-')) return (row.dataset.sizes || '').split(',').filter(Boolean);
  return WIDGET_SIZES[id] || [];
}

/** The size a widget has when nobody picked one: medium, or an app widget's first (as app-widgets.js draws it). */
function rowDefaultSize(id, sizes) {
  if (id.startsWith('app-')) {
    const pick = ((_config || loadWidgetConfig()).apps || []).find((a) => `app-${a.k}` === id);
    return sizes.includes(pick?.s) ? pick.s : sizes[0];
  }
  return 'medium';
}

const SIZE_WORDS = {
  small: ['mgmt.dock_size_small', 'Small'],
  medium: ['mgmt.dock_size_medium', 'Medium'],
  large: ['mgmt.dock_size_large', 'Large'],
};

/** A size picker for a row whose widget has more than one size; saved at once, for this person. */
function addSizePicker(row, box) {
  const id = row.dataset.widgetId || '';
  const sizes = rowSizes(row);
  if (sizes.length < 2 || box.querySelector('.widget-size-select')) return;
  const select = document.createElement('select');
  select.className = 'tz-select-input widget-size-select';
  select.dataset.sizeFor = id;
  for (const size of sizes) {
    const [key, words] = SIZE_WORDS[size] || [size, size];
    const option = select.appendChild(document.createElement('option'));
    option.value = size;
    option.dataset.i18n = key;
    option.textContent = t(key, words);
  }
  const config = _config || loadWidgetConfig();
  select.value = sizes.includes(config.sizes?.[id]) ? config.sizes[id] : rowDefaultSize(id, sizes);
  select.addEventListener('change', () => {
    const now = _config || loadWidgetConfig();
    saveWidgetConfig({ sizes: { ...(now.sizes || {}), [id]: select.value } });
  });
  box.prepend(select);
}

/** The widget ids in the order the Settings list shows them. */
export function widgetOrder(list) {
  return Array.from(list.querySelectorAll('.widget-sortable-item'))
    .map((el) => /** @type {HTMLElement} */ (el).dataset.widgetId)
    .filter(Boolean);
}

function _widgetRowName(row) {
  return row.querySelector('.wdg-xs-bold-strong')?.textContent?.trim() || row.dataset.widgetId || '';
}

/** The row being dragged in Settings (one list, so one at a time). */
let _dragged = null;

/** Drag and drop on the widget list, for the rows there now and those app-widgets.js adds later. */
function bindRowDrag(list) {
  if (list.dataset.dragBound) return;
  list.dataset.dragBound = '1';
  const rowOf = (e) =>
    /** @type {HTMLElement | null} */ (e.target instanceof Element ? e.target.closest('.widget-sortable-item') : null);
  const clear = () =>
    list.querySelectorAll('.drag-over-top, .drag-over-bottom').forEach((i) => {
      i.classList.remove('drag-over-top', 'drag-over-bottom');
    });
  list.addEventListener('mousedown', (e) => {
    if (e.target instanceof Element && e.target.closest('.widget-ctrls')) e.stopPropagation();
  });
  list.addEventListener('dragstart', (e) => {
    const item = rowOf(e);
    if (!item) return;
    _dragged = item;
    item.classList.add('dragging');
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', item.dataset.widgetId || '');
  });
  list.addEventListener('dragend', () => {
    _dragged?.classList.remove('dragging');
    _dragged = null;
    clear();
  });
  list.addEventListener('dragover', (e) => {
    const item = rowOf(e);
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    if (!item || !_dragged || _dragged === item) return;
    const rect = item.getBoundingClientRect();
    const above = e.clientY < rect.top + rect.height / 2;
    item.classList.toggle('drag-over-top', above);
    item.classList.toggle('drag-over-bottom', !above);
  });
  list.addEventListener('dragleave', (e) => {
    const item = rowOf(e);
    if (!item) return;
    const rect = item.getBoundingClientRect();
    if (e.clientX < rect.left || e.clientX >= rect.right || e.clientY < rect.top || e.clientY >= rect.bottom) {
      item.classList.remove('drag-over-top', 'drag-over-bottom');
    }
  });
  list.addEventListener('drop', (e) => {
    const item = rowOf(e);
    e.preventDefault();
    if (!item || !_dragged || _dragged === item) return;
    const above = item.classList.contains('drag-over-top');
    clear();
    list.insertBefore(_dragged, above ? item : item.nextSibling);
    refreshWidgetMoveButtons(list);
    saveOrder(widgetOrder(list));
  });
}

/** Names the move buttons in the current language and switches off the ones at the list's ends. */
export function refreshWidgetMoveButtons(list) {
  const rows = Array.from(list.querySelectorAll('.widget-sortable-item'));
  rows.forEach((row, i) => {
    const name = _widgetRowName(row);
    row.querySelectorAll('.widget-move-btn').forEach((b) => {
      const btn = /** @type {HTMLButtonElement} */ (b);
      const up = btn.dataset.move === 'up';
      btn.disabled = up ? i === 0 : i === rows.length - 1;
      const label = up
        ? t('widget.move_up', 'Move {name} up', { name })
        : t('widget.move_down', 'Move {name} down', { name });
      btn.setAttribute('aria-label', label);
      btn.title = label;
    });
    row
      .querySelector('.widget-size-select')
      ?.setAttribute('aria-label', t('wdgsz.size_of', 'Size of {name}', { name }));
  });
}

/** Moves a widget row one place up or down, saves the order and keeps the keyboard focus on it. */
export function moveWidgetRow(list, row, dir, save) {
  const rows = Array.from(list.querySelectorAll('.widget-sortable-item'));
  const i = rows.indexOf(row);
  const j = dir === 'up' ? i - 1 : i + 1;
  if (i < 0 || j < 0 || j >= rows.length) return;
  list.insertBefore(row, dir === 'up' ? rows[j] : rows[j].nextSibling);
  refreshWidgetMoveButtons(list);
  save(widgetOrder(list));
  const same = row.querySelector(`.widget-move-btn[data-move="${dir}"]`);
  const target = same && !same.disabled ? same : row.querySelector('.widget-move-btn:not(:disabled)');
  target?.focus();
}

/**
 * The controls at the end of each widget row: its size (widgets-1), up and down buttons so the order
 * can be changed without dragging (APP-C), and its switch in a label with a finger-sized area.
 */
export function addWidgetMoveButtons(list, save) {
  list.querySelectorAll('.widget-sortable-item').forEach((el) => {
    const row = /** @type {HTMLElement} */ (el);
    if (row.querySelector('.widget-move')) return;
    const ctrls = document.createElement('div');
    ctrls.className = 'widget-ctrls';
    const box = ctrls.appendChild(document.createElement('div'));
    box.className = 'widget-move';
    for (const dir of ['up', 'down']) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'widget-move-btn';
      b.dataset.move = dir;
      b.textContent = dir === 'up' ? '↑' : '↓';
      b.addEventListener('mousedown', (e) => e.stopPropagation());
      b.addEventListener('click', () => moveWidgetRow(list, row, dir, save));
      box.appendChild(b);
    }
    const check = row.querySelector('input[type="checkbox"]');
    if (check) {
      const show = ctrls.appendChild(document.createElement('label'));
      show.className = 'widget-show';
      show.appendChild(check);
    }
    row.appendChild(ctrls);
    addSizePicker(row, ctrls);
  });
  refreshWidgetMoveButtons(list);
}

/* =========================================================================
   Clock Widget Logic
   ========================================================================= */
const _clockFmtCache = new Map();
const _tzAbbrFmtCache = new Map();

function getClockFormatter(format, tz) {
  const key = `${format}|${tz || 'auto'}`;
  let formatter = _clockFmtCache.get(key);
  if (!formatter) {
    /** @type {Intl.DateTimeFormatOptions} */ const opts = {
      hour: 'numeric',
      minute: 'numeric',
      second: 'numeric',
      hour12: format === '12',
    };
    if (tz && tz !== 'auto') opts.timeZone = tz;
    formatter = new Intl.DateTimeFormat('en-US', opts);
    if (_clockFmtCache.size > 16) _clockFmtCache.clear();
    _clockFmtCache.set(key, formatter);
  }
  return formatter;
}

function getTzAbbrFormatter(tz) {
  let formatter = _tzAbbrFmtCache.get(tz);
  if (!formatter) {
    formatter = new Intl.DateTimeFormat('en-US', { timeZone: tz, timeZoneName: 'short' });
    if (_tzAbbrFmtCache.size > 16) _tzAbbrFmtCache.clear();
    _tzAbbrFmtCache.set(tz, formatter);
  }
  return formatter;
}

let _lastClockMinuteKey = '';
let _lastClockDateKey = '';
let _lastClockTimeEl = null;
let _lastClockDateEl = null;

function resetClockCache() {
  _lastClockMinuteKey = '';
  _lastClockDateKey = '';
  _lastClockTimeEl = null;
  _lastClockDateEl = null;
}

function isWidgetMaximizedWindowVisible() {
  const nodes = document.querySelectorAll(
    '[data-snapped="maximize"], [data-maximized="true"], .maximized, .is-maximized'
  );
  for (let i = 0; i < nodes.length; i++) {
    const el = /** @type {HTMLElement} */ (nodes[i]);
    if (!el.isConnected || el.hidden || el.classList.contains('window-minimized')) continue;
    if (el.style.display === 'none' || el.style.visibility === 'hidden') continue;
    const modalOverlay = el.closest('.smart-modal-backdrop, .modal-overlay');
    if (modalOverlay && !modalOverlay.classList.contains('open')) continue;
    return true;
  }
  return false;
}

export function widgetsObscured() {
  if (typeof document === 'undefined') return false;
  if (document.hidden || document.body?.classList.contains('phone-page-open')) return true;
  if (
    document.documentElement.classList.contains('is-desktop-locked') ||
    document.body?.classList.contains('desktop-locked')
  ) {
    return true;
  }
  const saver = document.getElementById('desktop-screensaver');
  if (saver && saver.style.display !== 'none' && (saver.classList.contains('active') || Boolean(saver.style.display))) {
    return true;
  }
  return isWidgetMaximizedWindowVisible();
}

export function updateClock() {
  if (widgetsObscured()) return;
  const clockWidget = document.getElementById('widget-clock');
  if (!clockWidget || clockWidget.style.display === 'none') return;

  const now = new Date();
  const format = _config?.clockFormat || state.clockFormat || '24';
  const tz = _config?.clockTimezone || 'auto';

  const timeEl = document.getElementById('w-clock-time');
  const secEl = document.getElementById('w-clock-sec');
  const ampmEl = document.getElementById('w-clock-ampm');
  const dateEl = document.getElementById('w-clock-date');
  const tzBadge = document.getElementById('w-clock-tz');

  const locale = currentLocale();
  const minuteBucket = Math.floor(now.getTime() / 60000);
  const minuteKey = `${minuteBucket}|${format}|${tz}|${locale}`;

  // Fast path: within the same minute & config, only update the seconds text node (zero Intl allocations).
  if (minuteKey === _lastClockMinuteKey && _lastClockTimeEl === timeEl) {
    if (secEl) {
      const nextSec = `:${String(now.getSeconds()).padStart(2, '0')}`;
      if (secEl.textContent !== nextSec) secEl.textContent = nextSec;
    }
    return;
  }

  let hoursStr = '';
  let minutes = '';
  let seconds = '';
  let ampm = '';
  let tzAbbr = '';

  try {
    const parts = getClockFormatter(format, tz).formatToParts(now);
    for (const part of parts) {
      if (part.type === 'hour') hoursStr = part.value.padStart(2, '0');
      else if (part.type === 'minute') minutes = part.value.padStart(2, '0');
      else if (part.type === 'second') seconds = part.value.padStart(2, '0');
      else if (part.type === 'dayPeriod') ampm = part.value.toUpperCase();
    }
    if (format === '12' && hoursStr.startsWith('0')) {
      hoursStr = hoursStr.replace(/^0/, '');
    }

    if (tz && tz !== 'auto') {
      const tzPart = getTzAbbrFormatter(tz)
        .formatToParts(now)
        .find((p) => p.type === 'timeZoneName');
      if (tzPart) tzAbbr = tzPart.value;
    }
  } catch (e) {
    let hours = now.getHours();
    minutes = String(now.getMinutes()).padStart(2, '0');
    seconds = String(now.getSeconds()).padStart(2, '0');
    if (format === '12') {
      ampm = hours >= 12 ? 'PM' : 'AM';
      hours = hours % 12 || 12;
    }
    hoursStr = format === '12' ? String(hours) : String(hours).padStart(2, '0');
  }

  _lastClockMinuteKey = minuteKey;
  _lastClockTimeEl = timeEl;

  if (timeEl && timeEl.childNodes[0]) {
    timeEl.childNodes[0].nodeValue = `${hoursStr}:${minutes}`;
  }
  if (secEl) {
    secEl.textContent = `:${seconds}`;
  }
  if (ampmEl) {
    ampmEl.textContent = ampm;
  }
  const dateKey = `${Math.floor(now.getTime() / 900000)}|${tz}|${locale}`;
  if (dateEl && (dateKey !== _lastClockDateKey || _lastClockDateEl !== dateEl || !dateEl.textContent)) {
    _lastClockDateKey = dateKey;
    _lastClockDateEl = dateEl;
    try {
      /** @type {Intl.DateTimeFormatOptions} */ const dateOpts = {
        weekday: 'long',
        month: 'short',
        day: 'numeric',
        year: 'numeric',
      };
      if (tz && tz !== 'auto') dateOpts.timeZone = tz;
      const dateStr = formatDate(now, dateOpts);
      dateEl.textContent = dateStr;
    } catch (e) {
      dateEl.textContent = now.toDateString();
    }
  }
  if (tzBadge) {
    if (tz && tz !== 'auto') {
      const city = tz.split('/').pop().replace(/_/g, ' ');
      tzBadge.textContent = `${tzAbbr || city} • ${format === '12' ? '12H' : '24H'}`;
      tzBadge.title = t('w.tz_title', 'Time zone: {tz} ({abbr}). Click to change it.', { tz, abbr: tzAbbr || city });
    } else {
      tzBadge.textContent = format === '12' ? '12H' : '24H';
      tzBadge.title = t('ui.local_timezone_click_to_change', 'Local timezone - click to change');
    }
  }
}

/* =========================================================================
   Calendar & Official Holidays Logic
   ========================================================================= */
const COUNTRY_NAMES = {
  US: 'United States',
  GB: 'United Kingdom',
  DE: 'Germany',
  FR: 'France',
  ES: 'Spain',
  IT: 'Italy',
  CA: 'Canada',
  AU: 'Australia',
  JP: 'Japan',
  CN: 'China',
  CH: 'Switzerland',
  AT: 'Austria',
  NL: 'Netherlands',
  SE: 'Sweden',
  NO: 'Norway',
  DK: 'Denmark',
  PL: 'Poland',
  BR: 'Brazil',
  MX: 'Mexico',
  IN: 'India',
};

const HOLIDAY_CACHE_PREFIX = 'kiboto_holidays_';

export function getActiveCountry() {
  const cfg = _config || loadWidgetConfig();
  if (cfg.calendarCountry && cfg.calendarCountry !== 'auto') {
    return cfg.calendarCountry.toUpperCase();
  }
  // Try weatherCountry if set (e.g. user selected New York -> "US")
  if (cfg.weatherCountry && cfg.weatherCountry.trim()) {
    const wc = cfg.weatherCountry.trim().toUpperCase();
    if (wc.length === 2) return wc;
  }
  // Try navigator locale
  try {
    const lang = (navigator.language || navigator.userLanguage || '').toUpperCase();
    if (lang.includes('-')) {
      const parts = lang.split('-');
      if (parts[1] && parts[1].length === 2) return parts[1];
    }
  } catch (e) {}
  // Try timezone
  try {
    const tz = (Intl.DateTimeFormat().resolvedOptions().timeZone || '').toUpperCase();
    if (
      tz.startsWith('AMERICA/NEW_YORK') ||
      tz.startsWith('AMERICA/CHICAGO') ||
      tz.startsWith('AMERICA/LOS_ANGELES') ||
      tz.startsWith('AMERICA/DENVER') ||
      tz.startsWith('AMERICA/PHOENIX')
    )
      return 'US';
    if (tz.startsWith('AMERICA/TORONTO') || tz.startsWith('AMERICA/VANCOUVER') || tz.startsWith('AMERICA/MONTREAL'))
      return 'CA';
    if (tz.startsWith('EUROPE/BERLIN')) return 'DE';
    if (tz.startsWith('EUROPE/LONDON')) return 'GB';
    if (tz.startsWith('EUROPE/PARIS')) return 'FR';
    if (tz.startsWith('EUROPE/MADRID')) return 'ES';
    if (tz.startsWith('EUROPE/ROME')) return 'IT';
    if (tz.startsWith('EUROPE/ZURICH')) return 'CH';
    if (tz.startsWith('EUROPE/VIENNA')) return 'AT';
    if (tz.startsWith('EUROPE/AMSTERDAM')) return 'NL';
    if (tz.startsWith('ASIA/SHANGHAI') || tz.startsWith('ASIA/CHONGQING')) return 'CN';
    if (tz.startsWith('ASIA/TOKYO')) return 'JP';
    if (tz.startsWith('AUSTRALIA/')) return 'AU';
    if (tz.startsWith('AMERICA/SAO_PAULO')) return 'BR';
    if (tz.startsWith('AMERICA/MEXICO_CITY')) return 'MX';
  } catch (e) {}
  return 'US';
}

function getEasterSunday(year) {
  const a = year % 19;
  const b = Math.floor(year / 100);
  const c = year % 100;
  const d = Math.floor(b / 4);
  const e = b % 4;
  const f = Math.floor((b + 8) / 25);
  const g = Math.floor((b - f + 1) / 3);
  const h = (19 * a + b - d - g + 15) % 30;
  const i = Math.floor(c / 4);
  const k = c % 4;
  const l = (32 + 2 * e + 2 * i - h - k) % 7;
  const m = Math.floor((a + 11 * h + 22 * l) / 451);
  const month = Math.floor((h + l - 7 * m + 114) / 31) - 1;
  const day = ((h + l - 7 * m + 114) % 31) + 1;
  return new Date(year, month, day);
}

function addDays(date, days) {
  const res = new Date(date);
  res.setDate(res.getDate() + days);
  return res;
}

function getNthWeekdayOfMonth(year, month, dayOfWeek, n) {
  const firstDay = new Date(year, month, 1);
  let day = 1 + ((dayOfWeek - firstDay.getDay() + 7) % 7);
  day += (n - 1) * 7;
  return new Date(year, month, day);
}

function getLastWeekdayOfMonth(year, month, dayOfWeek) {
  const lastDay = new Date(year, month + 1, 0);
  const diff = (lastDay.getDay() - dayOfWeek + 7) % 7;
  return new Date(year, month, lastDay.getDate() - diff);
}

/** A day as YYYY-MM-DD; a month or day past either end rolls into the next or last year
 *  (month 12 of 2026 is January 2027, month -1 is December of the year before). */
export function toDateKey(year, month, day) {
  const d = new Date(year, month, day, 12);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

/** The days the calendar asks events for around a month (0-based): from the first of the month
 *  before to the 28th of the month after, across the turn of the year.
 *  @returns {[string, string]} */
export function eventRange(year, month) {
  return [toDateKey(year, month - 1, 1), toDateKey(year, month + 1, 28)];
}

function addHolidayEntry(map, date, name, localName) {
  const key = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
  if (!map[key]) map[key] = [];
  map[key].push({ name, localName: localName || name });
}

function getBuiltInHolidays(year, countryCode) {
  const map = {};
  const easter = getEasterSunday(year);

  if (countryCode === 'US') {
    addHolidayEntry(map, new Date(year, 0, 1), "New Year's Day");
    addHolidayEntry(map, getNthWeekdayOfMonth(year, 0, 1, 3), 'Martin Luther King, Jr. Day');
    addHolidayEntry(map, getNthWeekdayOfMonth(year, 1, 1, 3), "Washington's Birthday (Presidents' Day)");
    addHolidayEntry(map, getLastWeekdayOfMonth(year, 4, 1), 'Memorial Day');
    addHolidayEntry(map, new Date(year, 5, 19), 'Juneteenth National Independence Day');
    addHolidayEntry(map, new Date(year, 6, 4), 'Independence Day');
    addHolidayEntry(map, getNthWeekdayOfMonth(year, 8, 1, 1), 'Labor Day');
    addHolidayEntry(map, getNthWeekdayOfMonth(year, 9, 1, 2), "Columbus Day / Indigenous Peoples' Day");
    addHolidayEntry(map, new Date(year, 10, 11), 'Veterans Day');
    addHolidayEntry(map, getNthWeekdayOfMonth(year, 10, 4, 4), 'Thanksgiving Day');
    addHolidayEntry(map, new Date(year, 11, 25), 'Christmas Day');
  } else if (countryCode === 'DE') {
    addHolidayEntry(map, new Date(year, 0, 1), "New Year's Day", 'Neujahr');
    addHolidayEntry(map, addDays(easter, -2), 'Good Friday', 'Karfreitag');
    addHolidayEntry(map, addDays(easter, 1), 'Easter Monday', 'Ostermontag');
    addHolidayEntry(map, new Date(year, 4, 1), 'Labor Day', 'Tag der Arbeit');
    addHolidayEntry(map, addDays(easter, 39), 'Ascension Day', 'Christi Himmelfahrt');
    addHolidayEntry(map, addDays(easter, 50), 'Whit Monday', 'Pfingstmontag');
    addHolidayEntry(map, new Date(year, 9, 3), 'German Unity Day', 'Tag der Deutschen Einheit');
    addHolidayEntry(map, new Date(year, 11, 25), 'Christmas Day', '1. Weihnachtstag');
    addHolidayEntry(map, new Date(year, 11, 26), "St. Stephen's Day", '2. Weihnachtstag');
  } else if (countryCode === 'GB') {
    addHolidayEntry(map, new Date(year, 0, 1), "New Year's Day");
    addHolidayEntry(map, addDays(easter, -2), 'Good Friday');
    addHolidayEntry(map, addDays(easter, 1), 'Easter Monday');
    addHolidayEntry(map, getNthWeekdayOfMonth(year, 4, 1, 1), 'Early May Bank Holiday');
    addHolidayEntry(map, getLastWeekdayOfMonth(year, 4, 1), 'Spring Bank Holiday');
    addHolidayEntry(map, getLastWeekdayOfMonth(year, 7, 1), 'Summer Bank Holiday');
    addHolidayEntry(map, new Date(year, 11, 25), 'Christmas Day');
    addHolidayEntry(map, new Date(year, 11, 26), 'Boxing Day');
  } else if (countryCode === 'FR') {
    addHolidayEntry(map, new Date(year, 0, 1), "New Year's Day", "Jour de l'An");
    addHolidayEntry(map, addDays(easter, 1), 'Easter Monday', 'Lundi de Pâques');
    addHolidayEntry(map, new Date(year, 4, 1), 'Labour Day', 'Fête du Travail');
    addHolidayEntry(map, new Date(year, 4, 8), 'Victory in Europe Day', 'Victoire 1945');
    addHolidayEntry(map, addDays(easter, 39), 'Ascension Day', 'Ascension');
    addHolidayEntry(map, addDays(easter, 50), 'Whit Monday', 'Lundi de Pentecôte');
    addHolidayEntry(map, new Date(year, 6, 14), 'Bastille Day', 'Fête Nationale');
    addHolidayEntry(map, new Date(year, 7, 15), 'Assumption Day', 'Assomption');
    addHolidayEntry(map, new Date(year, 10, 1), "All Saints' Day", 'La Toussaint');
    addHolidayEntry(map, new Date(year, 10, 11), 'Armistice Day', 'Armistice 1918');
    addHolidayEntry(map, new Date(year, 11, 25), 'Christmas Day', 'Noël');
  } else if (countryCode === 'ES') {
    addHolidayEntry(map, new Date(year, 0, 1), "New Year's Day", 'Año Nuevo');
    addHolidayEntry(map, new Date(year, 0, 6), 'Epiphany', 'Día de Reyes');
    addHolidayEntry(map, addDays(easter, -2), 'Good Friday', 'Viernes Santo');
    addHolidayEntry(map, new Date(year, 4, 1), 'Labour Day', 'Fiesta del Trabajo');
    addHolidayEntry(map, new Date(year, 7, 15), 'Assumption of Mary', 'Asunción de la Virgen');
    addHolidayEntry(map, new Date(year, 9, 12), 'National Day of Spain', 'Fiesta Nacional de España');
    addHolidayEntry(map, new Date(year, 10, 1), "All Saints' Day", 'Todos los Santos');
    addHolidayEntry(map, new Date(year, 11, 6), 'Constitution Day', 'Día de la Constitución');
    addHolidayEntry(map, new Date(year, 11, 8), 'Immaculate Conception', 'Inmaculada Concepción');
    addHolidayEntry(map, new Date(year, 11, 25), 'Christmas Day', 'Navidad');
  } else if (countryCode === 'CA') {
    addHolidayEntry(map, new Date(year, 0, 1), "New Year's Day");
    addHolidayEntry(map, addDays(easter, -2), 'Good Friday');
    const vDay = new Date(year, 4, 24 - ((new Date(year, 4, 24).getDay() - 1 + 7) % 7));
    addHolidayEntry(map, vDay, 'Victoria Day');
    addHolidayEntry(map, new Date(year, 6, 1), 'Canada Day');
    addHolidayEntry(map, getNthWeekdayOfMonth(year, 8, 1, 1), 'Labour Day');
    addHolidayEntry(map, new Date(year, 8, 30), 'Truth and Reconciliation Day');
    addHolidayEntry(map, getNthWeekdayOfMonth(year, 9, 1, 2), 'Thanksgiving Day');
    addHolidayEntry(map, new Date(year, 10, 11), 'Remembrance Day');
    addHolidayEntry(map, new Date(year, 11, 25), 'Christmas Day');
    addHolidayEntry(map, new Date(year, 11, 26), 'Boxing Day');
  } else if (countryCode === 'AU') {
    addHolidayEntry(map, new Date(year, 0, 1), "New Year's Day");
    addHolidayEntry(map, new Date(year, 0, 26), 'Australia Day');
    addHolidayEntry(map, addDays(easter, -2), 'Good Friday');
    addHolidayEntry(map, addDays(easter, 1), 'Easter Monday');
    addHolidayEntry(map, new Date(year, 3, 25), 'ANZAC Day');
    addHolidayEntry(map, getNthWeekdayOfMonth(year, 5, 1, 2), "King's Birthday");
    addHolidayEntry(map, new Date(year, 11, 25), 'Christmas Day');
    addHolidayEntry(map, new Date(year, 11, 26), 'Boxing Day');
  } else if (countryCode === 'JP') {
    addHolidayEntry(map, new Date(year, 0, 1), "New Year's Day", '元日');
    addHolidayEntry(map, getNthWeekdayOfMonth(year, 0, 1, 2), 'Coming of Age Day', '成人の日');
    addHolidayEntry(map, new Date(year, 1, 11), 'National Foundation Day', '建国記念の日');
    addHolidayEntry(map, new Date(year, 1, 23), "Emperor's Birthday", '天皇誕生日');
    addHolidayEntry(map, new Date(year, 2, 20), 'Vernal Equinox Day', '春分の日');
    addHolidayEntry(map, new Date(year, 3, 29), 'Showa Day', '昭和の日');
    addHolidayEntry(map, new Date(year, 4, 3), 'Constitution Memorial Day', '憲法記念日');
    addHolidayEntry(map, new Date(year, 4, 4), 'Greenery Day', 'みどりの日');
    addHolidayEntry(map, new Date(year, 4, 5), "Children's Day", 'こどもの日');
    addHolidayEntry(map, getNthWeekdayOfMonth(year, 6, 1, 3), 'Marine Day', '海の日');
    addHolidayEntry(map, new Date(year, 7, 11), 'Mountain Day', '山の日');
    addHolidayEntry(map, getNthWeekdayOfMonth(year, 8, 1, 3), 'Respect for the Aged Day', '敬老の日');
    addHolidayEntry(map, new Date(year, 8, 23), 'Autumnal Equinox Day', '秋分の日');
    addHolidayEntry(map, getNthWeekdayOfMonth(year, 9, 1, 2), 'Sports Day', 'スポーツの日');
    addHolidayEntry(map, new Date(year, 10, 3), 'Culture Day', '文化の日');
    addHolidayEntry(map, new Date(year, 10, 23), 'Labor Thanksgiving Day', '勤労感謝の日');
  } else if (countryCode === 'CN') {
    addHolidayEntry(map, new Date(year, 0, 1), "New Year's Day", '元旦');
    addHolidayEntry(map, new Date(year, 3, 4), 'Tomb Sweeping Day', '清明节');
    addHolidayEntry(map, new Date(year, 4, 1), 'Labour Day', '劳动节');
    addHolidayEntry(map, new Date(year, 9, 1), 'National Day', '国庆节');
    addHolidayEntry(map, new Date(year, 9, 2), 'National Day (Golden Week)', '国庆节');
    addHolidayEntry(map, new Date(year, 9, 3), 'National Day (Golden Week)', '国庆节');
  } else {
    addHolidayEntry(map, new Date(year, 0, 1), "New Year's Day");
    addHolidayEntry(map, addDays(easter, -2), 'Good Friday');
    addHolidayEntry(map, addDays(easter, 1), 'Easter Monday');
    addHolidayEntry(map, new Date(year, 4, 1), "International Workers' Day");
    addHolidayEntry(map, new Date(year, 11, 25), 'Christmas Day');
  }
  return map;
}

async function fetchOnlineHolidays(year, countryCode) {
  const cacheKey = `${HOLIDAY_CACHE_PREFIX}${countryCode}_${year}`;
  try {
    const res = await fetch(`https://date.nager.at/api/v3/PublicHolidays/${year}/${countryCode}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const items = await res.json();
    if (Array.isArray(items) && items.length) {
      const holidayMap = {};
      items.forEach((item) => {
        if (!item.date) return;
        if (!holidayMap[item.date]) holidayMap[item.date] = [];
        holidayMap[item.date].push({
          name: item.name,
          localName: item.localName || item.name,
        });
      });
      _holidayData[`${countryCode}_${year}`] = holidayMap;
      try {
        localStorage.setItem(cacheKey, JSON.stringify(holidayMap));
      } catch (e) {}

      if (_calViewDate.getFullYear() === year) {
        renderCalendar();
      }
      return holidayMap;
    }
  } catch (err) {
    // Graceful offline fallback
  }
  return null;
}

export function getHolidaysForYear(year, countryCode) {
  const key = `${countryCode}_${year}`;
  if (_holidayData[key]) {
    return _holidayData[key];
  }
  try {
    const cached = localStorage.getItem(`${HOLIDAY_CACHE_PREFIX}${countryCode}_${year}`);
    if (cached) {
      const parsed = JSON.parse(cached);
      if (parsed && typeof parsed === 'object') {
        _holidayData[key] = parsed;
        return parsed;
      }
    }
  } catch (e) {}

  const builtIn = getBuiltInHolidays(year, countryCode);
  _holidayData[key] = builtIn;

  fetchOnlineHolidays(year, countryCode);

  return builtIn;
}

function showCalendarTooltip(targetEl, name, dateStr) {
  let tooltip = document.getElementById('cal-holiday-tooltip');
  if (!tooltip) {
    tooltip = document.createElement('div');
    tooltip.id = 'cal-holiday-tooltip';
    tooltip.className = 'cal-holiday-tooltip';
    document.body.appendChild(tooltip);
  }

  const country = getActiveCountry();

  tooltip.innerHTML = `
    <span class="cal-holiday-tooltip-icon">🎉</span>
    <div>
      <div class="cal-holiday-tooltip-name">${escapeHtml(name)}</div>
      <div class="cal-holiday-tooltip-sub">${dateStr ? escapeHtml(dateStr) + ' • ' : ''}${escapeHtml(t('w.holiday_in', 'Public holiday ({country})', { country }))}</div>
    </div>
  `;
  tooltip.style.display = 'flex';

  const rect = targetEl.getBoundingClientRect();
  const tooltipRect = tooltip.getBoundingClientRect();

  const halfW = (tooltipRect.width || 170) / 2;
  let left = rect.left + rect.width / 2;
  left = Math.max(halfW + 10, Math.min(window.innerWidth - halfW - 10, left));

  let top = rect.top - 8;
  let isBelow = false;
  if (top - (tooltipRect.height || 42) < 10) {
    top = rect.bottom + 8;
    isBelow = true;
  }

  tooltip.classList.toggle('pos-below', isBelow);
  tooltip.style.left = `${left}px`;
  tooltip.style.top = `${top}px`;

  requestAnimationFrame(() => {
    tooltip.classList.add('visible');
  });

  const glanceBar = document.getElementById('w-cal-glance-bar');
  if (glanceBar) {
    glanceBar.className = 'cal-glance-bar';
    glanceBar.innerHTML = `<span class="cal-glance-bar-icon">🎉</span> <span><strong>${escapeHtml(dateStr || '')}:</strong> ${escapeHtml(name)}</span>`;
  }
}

function hideCalendarTooltip() {
  const tooltip = document.getElementById('cal-holiday-tooltip');
  if (tooltip) {
    tooltip.classList.remove('visible');
    setTimeout(() => {
      if (!tooltip.classList.contains('visible')) {
        tooltip.style.display = 'none';
      }
    }, 150);
  }
  renderGlanceBarForCurrentView();
}

function renderGlanceBarForCurrentView() {
  const glanceBar = document.getElementById('w-cal-glance-bar');
  if (!glanceBar) return;

  const year = _calViewDate.getFullYear();
  const month = _calViewDate.getMonth();
  const today = new Date();
  const country = getActiveCountry();
  const config = _config || loadWidgetConfig();

  if (config.calendarHolidays === false) {
    glanceBar.style.display = 'none';
    return;
  }
  glanceBar.style.display = 'flex';

  const holidaysYear = getHolidaysForYear(year, country);
  const totalDays = new Date(year, month + 1, 0).getDate();
  const monthHolidays = [];

  for (let d = 1; d <= totalDays; d++) {
    const key = toDateKey(year, month, d);
    const holidayList = holidaysYear[key];
    if (holidayList && holidayList.length > 0) {
      const name = holidayList
        .map((h) => h.name || h.localName)
        .filter((v, idx, arr) => arr.indexOf(v) === idx)
        .join(' / ');
      const dateStr = `${formatDate(new Date(year, month, d))} ${d}`;
      monthHolidays.push({ day: d, name, dateStr });
    }
  }

  if (!monthHolidays.length) {
    glanceBar.className = 'cal-glance-bar empty';
    glanceBar.replaceChildren(
      Object.assign(document.createElement('span'), {
        textContent: t('w.no_holidays', 'No public holidays this month'),
      })
    );
    return;
  }

  let target = null;
  const isCurrentMonth = today.getFullYear() === year && today.getMonth() === month;
  if (isCurrentMonth) {
    target = monthHolidays.find((h) => h.day >= today.getDate());
  }
  if (!target) {
    target = monthHolidays[0];
  }

  glanceBar.className = 'cal-glance-bar';
  glanceBar.innerHTML = `<span class="cal-glance-bar-icon">✨</span> <span>${escapeHtml(target.dateStr)}: ${escapeHtml(target.name)}</span>`;
  glanceBar.title = t('w.holiday_title', '{date}: {name} (public holiday)', {
    date: target.dateStr,
    name: target.name,
  });
  if (target && target.day) {
    glanceBar.dataset.dateKey = toDateKey(year, month, target.day);
  } else {
    delete glanceBar.dataset.dateKey;
  }
}

/**
 * "November 2026" (or "Nov 2026") in the app's language.
 * @param {number} year
 * @param {number} month
 * @param {'long' | 'short' | 'narrow'} [width]
 */
export function monthTitle(year, month, width = 'long') {
  return new Intl.DateTimeFormat(currentLocale(), { month: width, year: 'numeric' }).format(new Date(year, month, 1));
}

/** Two-letter weekday heads, Sunday first, in the app's language ("Su Mo" / "So Mo" / "周日"). */
export function weekdayInitials() {
  const fmt = new Intl.DateTimeFormat(currentLocale(), { weekday: 'short' });
  return Array.from({ length: 7 }, (_, i) =>
    fmt
      .format(new Date(2023, 0, 1 + i))
      .replace('.', '')
      .slice(0, 2)
  );
}

export function renderCalendar() {
  const calWidget = document.getElementById('widget-calendar');
  if (!calWidget || calWidget.style.display === 'none') return;

  const grid = document.getElementById('w-calendar-grid');
  const monthBadge = document.getElementById('w-cal-month');
  const countryBadge = document.getElementById('w-cal-country-badge');
  if (!grid) return;

  const config = _config || loadWidgetConfig();
  const year = _calViewDate.getFullYear();
  const month = _calViewDate.getMonth();
  const today = new Date();

  const country = getActiveCountry();
  const countryFullName = COUNTRY_NAMES[country] || country;

  if (countryBadge) {
    countryBadge.textContent = country;
    countryBadge.title = t('w.holidays_of', 'Public holidays: {name} ({country}). Click to change.', {
      name: countryFullName,
      country,
    });
  }

  if (monthBadge) {
    monthBadge.textContent = monthTitle(year, month, 'short').toUpperCase();
  }

  const holidaysEnabled = config.calendarHolidays !== false;
  const holidaysYear = holidaysEnabled ? getHolidaysForYear(year, country) : {};

  const prevMonthDate = new Date(year, month - 1, 1);
  const prevYear = prevMonthDate.getFullYear();
  const prevMonthIdx = prevMonthDate.getMonth();
  const prevHolidaysYear = holidaysEnabled && prevYear !== year ? getHolidaysForYear(prevYear, country) : holidaysYear;

  const nextMonthDate = new Date(year, month + 1, 1);
  const nextYear = nextMonthDate.getFullYear();
  const nextMonthIdx = nextMonthDate.getMonth();
  const nextHolidaysYear = holidaysEnabled && nextYear !== year ? getHolidaysForYear(nextYear, country) : holidaysYear;

  const firstDay = new Date(year, month, 1).getDay(); // 0 is Sun
  const totalDays = new Date(year, month + 1, 0).getDate();
  const prevMonthTotalDays = new Date(year, month, 0).getDate();

  let html = '';
  weekdayInitials().forEach((d) => {
    html += `<div class="cal-weekday">${escapeHtml(d)}</div>`;
  });

  // Previous month padding
  for (let i = firstDay - 1; i >= 0; i--) {
    const d = prevMonthTotalDays - i;
    const key = toDateKey(prevYear, prevMonthIdx, d);
    const holidayList = prevHolidaysYear[key];
    const isHoliday = !!holidayList && holidayList.length > 0;
    const holidayName = isHoliday
      ? holidayList
          .map((h) => h.name || h.localName)
          .filter((v, idx, arr) => arr.indexOf(v) === idx)
          .join(' / ')
      : '';
    const dateStr = `${formatDate(new Date(prevYear, prevMonthIdx, d))} ${d}`;
    let cls = 'cal-day cal-other-month';
    if (isHoliday) cls += ' cal-holiday';
    const dayEvents = _calendarEventsMap[key];
    if (dayEvents && dayEvents.length > 0) {
      cls += ' has-notes';
      if (dayEvents.some((e) => e.type === 'task')) cls += ' has-task';
    }
    html += `<div class="${cls}" data-day="${d}" ${isHoliday ? `data-holiday="${escapeHtml(holidayName)}" data-date-str="${dateStr}" title="${escapeHtml(holidayName)}"` : ''}>${d}</div>`;
  }

  // Current month days
  for (let d = 1; d <= totalDays; d++) {
    const isToday = today.getFullYear() === year && today.getMonth() === month && today.getDate() === d;
    const key = toDateKey(year, month, d);
    const holidayList = holidaysYear[key];
    const isHoliday = !!holidayList && holidayList.length > 0;
    const holidayName = isHoliday
      ? holidayList
          .map((h) => h.name || h.localName)
          .filter((v, idx, arr) => arr.indexOf(v) === idx)
          .join(' / ')
      : '';
    const dateStr = `${formatDate(new Date(year, month, d))} ${d}`;

    let cls = 'cal-day';
    if (isToday) cls += ' cal-today';
    if (isHoliday) cls += ' cal-holiday';
    const dayEvents = _calendarEventsMap[key];
    if (dayEvents && dayEvents.length > 0) {
      cls += ' has-notes';
      if (dayEvents.some((e) => e.type === 'task')) cls += ' has-task';
    }

    html += `<div class="${cls}" data-day="${d}" ${isHoliday ? `data-holiday="${escapeHtml(holidayName)}" data-date-str="${dateStr}" title="${escapeHtml(holidayName)}"` : ''}>${d}</div>`;
  }

  // Next month padding to complete grid
  const cellsRendered = firstDay + totalDays;
  const nextMonthPadding = (7 - (cellsRendered % 7)) % 7;
  for (let d = 1; d <= nextMonthPadding; d++) {
    const key = toDateKey(nextYear, nextMonthIdx, d);
    const holidayList = nextHolidaysYear[key];
    const isHoliday = !!holidayList && holidayList.length > 0;
    const holidayName = isHoliday
      ? holidayList
          .map((h) => h.name || h.localName)
          .filter((v, idx, arr) => arr.indexOf(v) === idx)
          .join(' / ')
      : '';
    const dateStr = `${formatDate(new Date(nextYear, nextMonthIdx, d))} ${d}`;
    let cls = 'cal-day cal-other-month';
    if (isHoliday) cls += ' cal-holiday';
    const dayEvents = _calendarEventsMap[key];
    if (dayEvents && dayEvents.length > 0) {
      cls += ' has-notes';
      if (dayEvents.some((e) => e.type === 'task')) cls += ' has-task';
    }
    html += `<div class="${cls}" data-day="${d}" ${isHoliday ? `data-holiday="${escapeHtml(holidayName)}" data-date-str="${dateStr}" title="${escapeHtml(holidayName)}"` : ''}>${d}</div>`;
  }

  grid.innerHTML = html;

  renderGlanceBarForCurrentView();
}

/* =========================================================================
   Weather Widget Logic
   ========================================================================= */
export function getWeatherInfo(code) {
  if (code === 0) return { icon: '☀️', desc: t('weather.clear', 'Clear sky') };
  if (code === 1) return { icon: '🌤️', desc: t('weather.mainly_clear', 'Mainly clear') };
  if (code === 2) return { icon: '⛅', desc: t('weather.partly_cloudy', 'Partly cloudy') };
  if (code === 3) return { icon: '☁️', desc: t('weather.overcast', 'Overcast') };
  if (code === 45 || code === 48) return { icon: '🌫️', desc: t('weather.fog', 'Foggy') };
  if (code >= 51 && code <= 55) return { icon: '🌦️', desc: t('weather.drizzle', 'Drizzle') };
  if (code >= 61 && code <= 65) return { icon: '🌧️', desc: t('weather.rain', 'Rain') };
  if (code >= 71 && code <= 77) return { icon: '🌨️', desc: t('weather.snow', 'Snow') };
  if (code >= 80 && code <= 82) return { icon: '🌧️', desc: t('weather.showers', 'Showers') };
  if (code >= 85 && code <= 86) return { icon: '🌨️', desc: t('weather.snow_showers', 'Snow showers') };
  if (code >= 95) return { icon: '⛈️', desc: t('weather.thunderstorm', 'Thunderstorm') };
  return { icon: '⛅', desc: t('weather.partly_cloudy', 'Partly cloudy') };
}

let _lastWeather = null;
let _weatherAsk = null;
// drawn from the cache before the language had loaded: draw it again in the reader's words
window.addEventListener('kiboto:lang-changed', () => {
  if (_weatherAsk) renderWeatherAsk(_weatherAsk);
  else if (_lastWeather) renderWeatherUI(_lastWeather);
  // the rows' arrows and size pickers are named with the widget's name: in the new words too, once
  // the rows have them (the app widgets' rows take theirs in the same event)
  setTimeout(() => {
    const list = document.getElementById('widget-sortable-list');
    if (list) refreshWidgetMoveButtons(list);
  }, 0);
});

/** Opens Widget settings at the place field (a click or Enter on the card; its "Choose a place" pill is a
 * picture of that, not a second control: a button inside the card's own button is not allowed). */
export function openWeatherPlace() {
  if (typeof window.openManagementWindow !== 'function') return;
  window.openManagementWindow('mgmt-sec-wallpaper', 'mgmt-pane-widgets');
  setTimeout(() => {
    const cityInput = document.getElementById('widget-weather-city-input');
    if (cityInput) {
      cityInput.focus();
      cityInput.classList.add('element-focus-pulse');
      setTimeout(() => cityInput.classList.remove('element-focus-pulse'), 1500);
    }
  }, 150);
}

/** A place was chosen, or the person picked "find it for me". Until then the card asks. */
export function weatherPlaceSet(cfg) {
  return !!(
    cfg &&
    (cfg.weatherAuto || (cfg.weatherCity || '').trim() || (cfg.weatherLat != null && cfg.weatherLon != null))
  );
}

function showWeatherBody(on) {
  const body = document.getElementById('w-weather-body');
  const ask = document.getElementById('w-weather-ask');
  if (body) body.style.display = on ? '' : 'none';
  if (ask) ask.hidden = on;
}

/** The card asks for a place: nothing set yet ('none'), or "find it for me" found nothing ('not_found'). */
export function renderWeatherAsk(reason = 'none') {
  _weatherAsk = reason;
  showWeatherBody(false);
  const text = document.getElementById('w-weather-ask-text');
  if (text) {
    text.textContent =
      reason === 'not_found'
        ? t('w.ask_place_not_found', 'Could not tell where this is. Choose a place to see its weather.')
        : t('w.ask_place', 'Choose a place to see its weather.');
  }
  const btn = document.getElementById('w-weather-ask-btn');
  if (btn) btn.textContent = t('w.choose_place', 'Choose a place');
  const badge = document.getElementById('w-weather-city');
  if (badge) badge.hidden = true;
}

export function renderWeatherUI(weatherData) {
  if (!weatherData) return;
  _lastWeather = weatherData;
  _weatherAsk = null;
  const weatherWidget = document.getElementById('widget-weather');
  if (!weatherWidget) return;
  showWeatherBody(true);
  const placeBadge = document.getElementById('w-weather-city');
  if (placeBadge) placeBadge.hidden = false;

  const cityBadge = document.getElementById('w-weather-city');
  const iconEl = document.getElementById('w-weather-icon');
  const tempEl = document.getElementById('w-weather-temp');
  const descEl = document.getElementById('w-weather-desc');
  const rangeEl = document.getElementById('w-weather-range');
  const detailsEl = document.getElementById('w-weather-details');

  const unit = _config?.weatherUnit || 'c';
  const toUnit = (c) => (unit === 'f' ? Math.round((c * 9) / 5 + 32) : Math.round(c));
  const unitSym = unit === 'f' ? '°F' : '°C';

  const info = getWeatherInfo(weatherData.code);

  if (cityBadge) {
    cityBadge.textContent = weatherData.city || t('w.local', 'Here');
    cityBadge.title = weatherData.city || t('w.detected', 'Found from this network');
  }
  if (iconEl) iconEl.textContent = info.icon;
  if (descEl) descEl.textContent = info.desc;
  if (tempEl) tempEl.textContent = `${toUnit(weatherData.tempC)}${unitSym}`;
  if (rangeEl) rangeEl.textContent = `H: ${toUnit(weatherData.highC)}° L: ${toUnit(weatherData.lowC)}°`;
  if (detailsEl) detailsEl.textContent = `💧 ${weatherData.humidity}% • 💨 ${Math.round(weatherData.wind)} km/h`;
}

export async function fetchWeather(force = false) {
  const config = _config || loadWidgetConfig();
  if (!config.enabled || !config.widgets.weather) return;
  if (!weatherPlaceSet(config)) {
    renderWeatherAsk('none');
    return;
  }

  let lat = config.weatherLat ?? null;
  let lon = config.weatherLon ?? null;
  let cityName = config.weatherCity?.trim() || '';

  // City-specific cache key to prevent stale cross-city data
  const cacheKey = `${WEATHER_CACHE_KEY}_${cityName || 'auto'}_${config.weatherUnit || 'c'}`;

  // Check cache first
  try {
    const cached = localStorage.getItem(cacheKey);
    if (cached) {
      const parsed = JSON.parse(cached);
      // Valid for 20 minutes (1200000 ms) unless force requested
      if (!force && Date.now() - parsed.timestamp < 1200000) {
        renderWeatherUI(parsed.data);
        return;
      }
      renderWeatherUI(parsed.data);
    }
  } catch (e) {}

  try {
    // 1. If city name is specified but no lat/lon, geocode it
    if (cityName && (lat == null || lon == null)) {
      const geoUrl = `https://geocoding-api.open-meteo.com/v1/search?name=${encodeURIComponent(cityName)}&count=1&language=en&format=json`;
      const geoRes = await fetch(geoUrl);
      const geoData = await geoRes.json();
      if (geoData.results && geoData.results.length) {
        lat = geoData.results[0].latitude;
        lon = geoData.results[0].longitude;
        cityName = geoData.results[0].name;
        // Save lat/lon to avoid repeat geocoding
        saveWidgetConfig({ weatherLat: lat, weatherLon: lon, weatherCity: cityName });
      }
    }

    // 2. "Find it for me": the browser's time zone names a city
    if ((lat == null || lon == null) && config.weatherAuto && !cityName) {
      let tzCity = '';
      try {
        const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || '';
        if (tz && tz.includes('/')) {
          tzCity = tz.split('/')[1].replace(/_/g, ' ');
        }
      } catch (e) {}

      if (tzCity) {
        const geoUrl = `https://geocoding-api.open-meteo.com/v1/search?name=${encodeURIComponent(tzCity)}&count=1&language=en&format=json`;
        const geoRes = await fetch(geoUrl);
        const geoData = await geoRes.json();
        if (geoData.results && geoData.results.length) {
          lat = geoData.results[0].latitude;
          lon = geoData.results[0].longitude;
          cityName = geoData.results[0].name;
        }
      }
    }

    // 3. Nothing found: ask for a place rather than show another city's weather
    if (lat == null || lon == null) {
      renderWeatherAsk('not_found');
      return;
    }

    const weatherUrl = `https://api.open-meteo.com/v1/forecast?latitude=${lat}&longitude=${lon}&current=temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m&daily=temperature_2m_max,temperature_2m_min&timezone=auto`;
    const res = await fetch(weatherUrl);
    if (!res.ok) throw new Error(`Weather fetch failed: ${res.status}`);
    const data = await res.json();

    const weatherData = {
      city: cityName,
      tempC: data.current.temperature_2m,
      humidity: data.current.relative_humidity_2m,
      code: data.current.weather_code,
      wind: data.current.wind_speed_10m,
      highC: data.daily?.temperature_2m_max?.[0] ?? data.current.temperature_2m,
      lowC: data.daily?.temperature_2m_min?.[0] ?? data.current.temperature_2m,
    };

    localStorage.setItem(
      cacheKey,
      JSON.stringify({
        timestamp: Date.now(),
        data: weatherData,
      })
    );

    renderWeatherUI(weatherData);
  } catch (err) {
    console.warn('Weather update error:', err);
    const descEl = document.getElementById('w-weather-desc');
    if (descEl) {
      descEl.textContent = t('ui.offline', 'Offline');
    }
  }
}

/* =========================================================================
   Weather City Autocomplete Dropdown
   ========================================================================= */
function initWeatherCityAutocomplete() {
  const cityInput = /** @type {HTMLInputElement} */ (document.getElementById('widget-weather-city-input'));
  const dropdown = document.getElementById('widget-weather-city-dropdown');
  const spinner = document.getElementById('widget-weather-city-spinner');
  if (!cityInput || !dropdown) return;

  function closeDropdown() {
    dropdown.style.display = 'none';
    dropdown.innerHTML = '';
    _currentSuggestions = [];
    _activeSuggestionIndex = -1;
    if (spinner) spinner.style.display = 'none';
  }

  function selectCity(item) {
    cityInput.value = item.name;
    closeDropdown();
    saveWidgetConfig({
      weatherCity: item.name,
      weatherLat: item.latitude,
      weatherLon: item.longitude,
      weatherCountry: item.country_code || item.country || '',
    });
    fetchWeather(true);
    const locationDesc = [item.name, item.admin1, item.country_code || item.country].filter(Boolean).join(', ');
    showToast(
      t('toast.weather_location_set_to', 'Weather location set to {locationDesc}', { locationDesc: locationDesc }),
      'success'
    );
  }

  function renderDropdown(items) {
    _currentSuggestions = items;
    _activeSuggestionIndex = -1;
    if (!items.length) {
      dropdown.innerHTML = `<div class="wcd-empty">${escapeHtml(t('w.no_cities', 'No city found with that name'))}</div>`;
      dropdown.style.display = 'block';
      return;
    }

    let html = '';
    items.forEach((item, idx) => {
      const region = [item.admin1, item.country].filter(Boolean).join(', ');
      const code = item.country_code || '';
      html += `
        <div class="weather-city-item" data-idx="${idx}">
          <div>
            <div class="weather-city-name">${escapeHtml(item.name || '')}</div>
            <div class="weather-city-sub">${escapeHtml(region)}</div>
          </div>
          ${code ? `<span class="weather-city-badge">${escapeHtml(code)}</span>` : ''}
        </div>
      `;
    });
    dropdown.innerHTML = html;
    dropdown.style.display = 'block';

    dropdown.querySelectorAll('.weather-city-item').forEach((el) => {
      el.addEventListener('click', (e) => {
        e.stopPropagation();
        const idx = parseInt(el.dataset.idx, 10);
        if (_currentSuggestions[idx]) {
          selectCity(_currentSuggestions[idx]);
        }
      });
      el.addEventListener('mouseenter', () => {
        const idx = parseInt(el.dataset.idx, 10);
        highlightSuggestion(idx);
      });
    });
  }

  function highlightSuggestion(index) {
    _activeSuggestionIndex = index;
    const items = dropdown.querySelectorAll('.weather-city-item');
    items.forEach((item, i) => {
      if (i === index) {
        item.classList.add('active');
        item.scrollIntoView({ block: 'nearest' });
      } else {
        item.classList.remove('active');
      }
    });
  }

  cityInput.addEventListener('input', (e) => {
    const q = /** @type {HTMLInputElement} */ (e.target).value.trim();
    if (_geoDebounceTimer) clearTimeout(_geoDebounceTimer);

    if (!q) {
      // Suggest returning to Auto-detect
      dropdown.innerHTML = `
        <div class="weather-city-item auto-detect-item wcd-pointer">
          <div>
            <div class="weather-city-name">📍 ${escapeHtml(t('w.auto_city', 'Find it for me'))}</div>
            <div class="weather-city-sub">${escapeHtml(t('w.auto_city_sub', 'From this network and time zone'))}</div>
          </div>
        </div>
      `;
      dropdown.style.display = 'block';
      dropdown.querySelector('.auto-detect-item')?.addEventListener('click', (ev) => {
        ev.stopPropagation();
        cityInput.value = '';
        closeDropdown();
        saveWidgetConfig({
          weatherCity: '',
          weatherLat: null,
          weatherLon: null,
          weatherCountry: '',
          weatherAuto: true,
        });
        fetchWeather(true);
        showToast(t('toast.weather_location_reset_to_auto_detect', 'Weather location reset to Auto-detect'), 'success');
      });
      if (spinner) spinner.style.display = 'none';
      return;
    }

    if (q.length < 2) {
      closeDropdown();
      return;
    }

    if (spinner) spinner.style.display = 'inline-block';

    _geoDebounceTimer = setTimeout(async () => {
      try {
        const res = await fetch(
          `https://geocoding-api.open-meteo.com/v1/search?name=${encodeURIComponent(q)}&count=6&language=en&format=json`
        );
        const data = await res.json();
        if (spinner) spinner.style.display = 'none';
        renderDropdown(data.results || []);
      } catch (err) {
        if (spinner) spinner.style.display = 'none';
        console.warn('Geocoding error:', err);
      }
    }, 250);
  });

  cityInput.addEventListener('keydown', (e) => {
    if (dropdown.style.display === 'none') {
      if (e.key === 'Enter') {
        e.preventDefault();
        const q = cityInput.value.trim();
        saveWidgetConfig({ weatherCity: q, weatherLat: null, weatherLon: null });
        fetchWeather(true);
        if (q) showToast(t('toast.weather_location_set_to_2', 'Weather location set to {q}', { q: q }), 'success');
        else
          showToast(t('toast.weather_location_set_to_auto_detect', 'Weather location set to Auto-detect'), 'success');
      }
      return;
    }

    if (e.key === 'ArrowDown') {
      e.preventDefault();
      const nextIdx = Math.min(_activeSuggestionIndex + 1, _currentSuggestions.length - 1);
      highlightSuggestion(nextIdx);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      const prevIdx = Math.max(_activeSuggestionIndex - 1, 0);
      highlightSuggestion(prevIdx);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (_activeSuggestionIndex >= 0 && _currentSuggestions[_activeSuggestionIndex]) {
        selectCity(_currentSuggestions[_activeSuggestionIndex]);
      } else if (_currentSuggestions.length > 0) {
        selectCity(_currentSuggestions[0]);
      } else {
        const q = cityInput.value.trim();
        closeDropdown();
        saveWidgetConfig({ weatherCity: q, weatherLat: null, weatherLon: null });
        fetchWeather(true);
      }
    } else if (e.key === 'Escape') {
      closeDropdown();
    }
  });

  // Close when clicking outside
  document.addEventListener('click', (e) => {
    if (!cityInput.contains(/** @type {Node} */ (e.target)) && !dropdown.contains(/** @type {Node} */ (e.target))) {
      closeDropdown();
    }
  });
}

export function setupWidgetSettingsEvents() {
  const toggleMaster = document.getElementById('widget-toggle-master');
  const posSelect = document.getElementById('widget-pos-select');
  const opacitySelect = document.getElementById('widget-opacity-select');
  const scaleSelect = document.getElementById('widget-scale-select');

  const chkClock = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-clock'));
  const chkAiAccel = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-ai-accelerator'));
  const chkCalendar = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-calendar'));
  const chkWeather = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-weather'));
  const chkSystem = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-system'));
  const chkNetwork = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-network'));
  const chkStorage = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-storage'));
  const chkUptime = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-uptime'));
  const chkDriveTemp = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-drive-temp'));
  const chkNetDial = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-net-dial'));
  const chkUpsGauge = /** @type {HTMLInputElement} */ (document.getElementById('w-cfg-ups-gauge'));
  const chkVms = /** @type {HTMLInputElement | null} */ (document.getElementById('w-cfg-vms'));

  const weatherUnitSelect = document.getElementById('widget-weather-unit-select');
  const resetBtn = document.getElementById('widget-reset-defaults-btn');

  if (toggleMaster) {
    toggleMaster.addEventListener('change', (e) => {
      saveWidgetConfig({ enabled: /** @type {HTMLInputElement} */ (e.target).checked });
    });
  }

  if (posSelect) {
    posSelect.addEventListener('change', (e) => {
      saveWidgetConfig({ position: /** @type {HTMLInputElement} */ (e.target).value });
    });
  }

  if (opacitySelect) {
    opacitySelect.addEventListener('change', (e) => {
      saveWidgetConfig({ opacity: /** @type {HTMLInputElement} */ (e.target).value });
    });
  }

  if (scaleSelect) {
    scaleSelect.addEventListener('change', (e) => {
      saveWidgetConfig({ scale: /** @type {HTMLInputElement} */ (e.target).value });
    });
  }

  const updateSubWidgets = () => {
    const widgets = {
      clock: chkClock ? chkClock.checked : true,
      ai_accelerator: chkAiAccel ? chkAiAccel.checked : true,
      calendar: chkCalendar ? chkCalendar.checked : false,
      weather: chkWeather ? chkWeather.checked : true,
      system: chkSystem ? chkSystem.checked : true,
      network: chkNetwork ? chkNetwork.checked : true,
      storage: chkStorage ? chkStorage.checked : true,
      uptime: chkUptime ? chkUptime.checked : false,
      drive_temp: chkDriveTemp ? chkDriveTemp.checked : true,
      net_dial: chkNetDial ? chkNetDial.checked : true,
      ups_gauge: chkUpsGauge ? chkUpsGauge.checked : true,
      vms: chkVms ? chkVms.checked : !!(_config || loadWidgetConfig()).widgets.vms,
    };
    saveWidgetConfig({ widgets });
  };

  if (chkClock) chkClock.addEventListener('change', updateSubWidgets);
  if (chkAiAccel) chkAiAccel.addEventListener('change', updateSubWidgets);
  if (chkCalendar) chkCalendar.addEventListener('change', updateSubWidgets);
  if (chkWeather) chkWeather.addEventListener('change', updateSubWidgets);
  if (chkSystem) chkSystem.addEventListener('change', updateSubWidgets);
  if (chkNetwork) chkNetwork.addEventListener('change', updateSubWidgets);
  if (chkStorage) chkStorage.addEventListener('change', updateSubWidgets);
  if (chkUptime) chkUptime.addEventListener('change', updateSubWidgets);
  if (chkDriveTemp) chkDriveTemp.addEventListener('change', updateSubWidgets);
  if (chkNetDial) chkNetDial.addEventListener('change', updateSubWidgets);
  if (chkUpsGauge) chkUpsGauge.addEventListener('change', updateSubWidgets);
  if (chkVms) chkVms.addEventListener('change', updateSubWidgets);

  if (weatherUnitSelect) {
    weatherUnitSelect.addEventListener('change', (e) => {
      saveWidgetConfig({ weatherUnit: /** @type {HTMLInputElement} */ (e.target).value });
      try {
        const config = _config || loadWidgetConfig();
        const cityName = config.weatherCity?.trim() || '';
        const cacheKey = `${WEATHER_CACHE_KEY}_${cityName || 'auto'}_${config.weatherUnit || 'c'}`;
        const cached = localStorage.getItem(cacheKey);
        if (cached) renderWeatherUI(JSON.parse(cached).data);
        else fetchWeather(true);
      } catch (err) {}
    });
  }

  // Initialize City Autocomplete Dropdown
  initWeatherCityAutocomplete();

  // Interactive header controls
  const tzBadge = document.getElementById('w-clock-tz');
  if (tzBadge) {
    tzBadge.addEventListener('click', (e) => {
      e.stopPropagation();
      const curFmt = _config?.clockFormat || state.clockFormat || '24';
      const nextFmt = curFmt === '24' ? '12' : '24';
      state.clockFormat = nextFmt;
      saveWidgetConfig({ clockFormat: nextFmt });
      updateClock();
    });
  }

  const calPrev = document.getElementById('w-cal-prev');
  const calNext = document.getElementById('w-cal-next');
  const calMonth = document.getElementById('w-cal-month');

  if (calPrev) {
    calPrev.addEventListener('click', (e) => {
      e.stopPropagation();
      _calViewDate.setMonth(_calViewDate.getMonth() - 1);
      renderCalendar();
    });
  }
  if (calNext) {
    calNext.addEventListener('click', (e) => {
      e.stopPropagation();
      _calViewDate.setMonth(_calViewDate.getMonth() + 1);
      renderCalendar();
    });
  }
  if (calMonth) {
    calMonth.addEventListener('click', (e) => {
      e.stopPropagation();
      _calViewDate = new Date();
      renderCalendar();
    });
  }

  const calCountrySelect = document.getElementById('widget-calendar-country-select');
  if (calCountrySelect) {
    calCountrySelect.addEventListener('change', (e) => {
      saveWidgetConfig({ calendarCountry: /** @type {HTMLInputElement} */ (e.target).value });
      renderCalendar();
      const cName =
        /** @type {HTMLInputElement} */ (e.target).value === 'auto'
          ? 'Auto-detect'
          : COUNTRY_NAMES[/** @type {HTMLInputElement} */ (e.target).value] ||
            /** @type {HTMLInputElement} */ (e.target).value;
      showToast(t('toast.calendar_holidays_set_to', 'Calendar holidays set to {cName}', { cName: cName }), 'success');
    });
  }

  const calHolidayToggle = document.getElementById('w-cfg-holiday-toggle');
  if (calHolidayToggle) {
    calHolidayToggle.addEventListener('change', (e) => {
      saveWidgetConfig({ calendarHolidays: /** @type {HTMLInputElement} */ (e.target).checked });
      renderCalendar();
      showToast(
        /** @type {HTMLInputElement} */ (e.target).checked
          ? t('toast.calendar_holidays_enabled', 'Calendar holidays enabled')
          : t('toast.calendar_holidays_disabled', 'Calendar holidays disabled'),
        'info'
      );
    });
  }

  const calCountryBadge = document.getElementById('w-cal-country-badge');
  if (calCountryBadge) {
    calCountryBadge.addEventListener('click', (e) => {
      e.stopPropagation();
      openWidgetsPane(); // the holidays' country is chosen there
    });
  }

  const calGrid = document.getElementById('w-calendar-grid');
  if (calGrid) {
    calGrid.addEventListener('mouseover', (e) => {
      const cell = /** @type {HTMLElement} */ (e.target).closest('.cal-day.cal-holiday');
      if (!cell) return;
      const holidayName = cell.getAttribute('data-holiday');
      const holidayDate = cell.getAttribute('data-date-str');
      if (holidayName) {
        showCalendarTooltip(cell, holidayName, holidayDate);
      }
    });

    calGrid.addEventListener('mouseout', (e) => {
      const cell = /** @type {HTMLElement} */ (e.target).closest('.cal-day.cal-holiday');
      if (cell) {
        hideCalendarTooltip();
      }
    });
  }

  const weatherTemp = document.getElementById('w-weather-temp');
  if (weatherTemp) {
    weatherTemp.addEventListener('click', (e) => {
      e.stopPropagation();
      const curUnit = _config?.weatherUnit || 'c';
      const nextUnit = curUnit === 'c' ? 'f' : 'c';
      saveWidgetConfig({ weatherUnit: nextUnit });
      try {
        const config = _config || loadWidgetConfig();
        const cityName = config.weatherCity?.trim() || '';
        const cacheKey = `${WEATHER_CACHE_KEY}_${cityName || 'auto'}_${nextUnit}`;
        const cached = localStorage.getItem(cacheKey);
        if (cached) renderWeatherUI(JSON.parse(cached).data);
        else fetchWeather(true);
      } catch (err) {}
    });
  }

  // the widget list: drag and drop, and the controls at the end of each row
  const sortableList = document.getElementById('widget-sortable-list');
  if (sortableList) {
    bindRowDrag(sortableList);
    addWidgetMoveButtons(sortableList, saveOrder);
  }

  if (resetBtn) {
    resetBtn.addEventListener('click', () =>
      showDangerConfirm(
        t('mw.reset_widgets_title', 'Reset the widgets?'),
        t(
          'mw.reset_widgets_msg',
          "Which widgets show, their order, places and settings, the weather place included, go back to Kiboto's defaults."
        ),
        resetWidgets,
        null,
        { okText: t('settings.reset_ok', 'Reset') }
      )
    );
  }
}

/** Every widget setting back to its default, the weather fetched again. */
function resetWidgets() {
  _config = JSON.parse(JSON.stringify(DEFAULT_CONFIG));
  try {
    localStorage.removeItem(STORAGE_KEY);
    // Clear any weather cache
    Object.keys(localStorage).forEach((k) => {
      if (k.startsWith(WEATHER_CACHE_KEY)) localStorage.removeItem(k);
    });
  } catch (e) {}
  applyWidgetConfig();
  syncWidgetSettingsUI();
  fetchWeather(true);
  showToast(t('toast.widgets_reset_to_defaults', 'Widgets reset to defaults'), 'info');
}

let _driveGridTall = -1;
let _lastDriveGridSig = '';
let _lastDriveCount = -1;
let _driveMeasureRaf = 0;

export function initWidgets() {
  _driveGridTall = -1;
  _lastDriveGridSig = '';
  _lastDriveCount = -1;
  if (_driveMeasureRaf && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(_driveMeasureRaf);
    _driveMeasureRaf = 0;
  }
  resetClockCache();
  loadWidgetConfig();
  applyWidgetConfig();
  // Widget settings and the clock/calendar pop-ups are in Mission Control (FE-04)
  onManagementDom(() => {
    setupTimezoneModalEvents();
  });
  onManagementDom(() => {
    setupWidgetSettingsEvents();
    syncWidgetSettingsUI();
  }, 'mgmt-sec-wallpaper');

  // Pre-fetch calendar events for desktop widget dots
  try {
    const y = _calViewDate.getFullYear();
    const m = _calViewDate.getMonth();
    fetchCalendarEvents(...eventRange(y, m));
  } catch (e) {}

  // Clock tick interval
  if (!_clockInterval) {
    _clockInterval = setInterval(updateClock, 1000);
  }

  // Weather refresh interval (every 20 minutes)
  if (!_weatherInterval) {
    _weatherInterval = setInterval(() => fetchWeather(), 20 * 60 * 1000);
  }

  _aiHwHint = '';
  const updateTopbarAiPill = (stats) => {
    if (!stats || (!stats.npu && !stats.gpu)) return;
    const npu = stats.npu || {};
    const gpu = stats.gpu || {};
    const hwLabel =
      npu.present && gpu.present
        ? t('wai.both_ready', 'NPU + GPU')
        : npu.present
          ? 'NPU'
          : gpu.present
            ? t('bench.gpu', 'GPU')
            : 'CPU';
    if (hwLabel !== _aiHwHint) {
      _aiHwHint = hwLabel;
      KibotoEventBus.emit('boot:ai', hwLabel);
    }
    const topText = document.getElementById('topbar-ai-accel-text');
    const topDot = document.getElementById('topbar-ai-accel-dot');
    if (!topText && !topDot) return;

    const reindex = stats.reindex_status;
    if (reindex && reindex.status === 'running' && reindex.total > 0 && reindex.completed < reindex.total) {
      const pct = reindex.percentage ?? Math.round((reindex.completed / reindex.total) * 100);
      const etaSec = reindex.eta_sec || 0;
      let etaShort = '';
      if (etaSec > 0) {
        if (etaSec < 60) etaShort = ` • ${Math.round(etaSec)}s`;
        else if (etaSec < 3600) etaShort = ` • ${Math.floor(etaSec / 60)}m`;
        else etaShort = ` • ${Math.floor(etaSec / 3600)}h ${Math.round((etaSec % 3600) / 60)}m`;
      }
      if (topText) {
        delete topText.dataset.aiDetailed;
        topText.dataset.aiReindexing = '1';
        topText.textContent = t('wai.reindexing', 'Re-indexing {pct}%{eta}', { pct, eta: etaShort });
      }
      if (topDot) {
        // light mode draws the dot in the theme's fill without a glow (57-light-surfaces.css)
        topDot.style.background = 'var(--kb-ai-dot, var(--brand))';
        topDot.style.boxShadow = 'var(--kb-ai-glow, 0 0 6px var(--brand))';
      }
      return;
    }

    if (!topText) return;
    if (topText.dataset.aiReindexing) {
      delete topText.dataset.aiReindexing;
      delete topText.dataset.aiDetailed;
    }
    if (topText.dataset.aiDetailed) return;

    const nUtil = typeof npu.util_pct === 'number' ? Math.min(100, Math.max(0, Math.round(npu.util_pct))) : 0;
    const gUtil = typeof gpu.util_pct === 'number' ? Math.min(100, Math.max(0, Math.round(gpu.util_pct))) : 0;

    let label = 'CPU';
    let dotBg = 'var(--muted)';
    let dotShadow = 'none';
    if (nUtil > 0 && gUtil > 0) {
      label = t('wai.dual', 'DUAL RUN');
      dotBg = 'var(--kb-ai-dot, var(--brand))';
      dotShadow = 'var(--kb-ai-glow, 0 0 6px var(--brand))';
    } else if (nUtil > 0 || (stats.ai_active && stats.ai_accelerator === 'npu')) {
      label = t('wai.npu', 'NPU RUN');
      dotBg = 'var(--kb-ai-dot, var(--brand))';
      dotShadow = 'var(--kb-ai-glow, 0 0 6px var(--brand))';
    } else if (gUtil > 0 || (stats.ai_active && (stats.ai_accelerator === 'gpu' || stats.ai_accelerator === 'arc'))) {
      label = t('wai.gpu', 'GPU RUN');
      dotBg = 'var(--kb-text-ai)';
      dotShadow = 'var(--kb-ai-glow, 0 0 6px var(--kb-text-ai))';
    } else if (npu.present && gpu.present) {
      label = t('wai.both_ready', 'NPU + GPU');
      dotBg = 'var(--kb-ai-dot, var(--ok2))';
      dotShadow = 'var(--kb-ai-glow, 0 0 6px var(--ok2))';
    } else if (npu.present) {
      label = 'NPU';
      dotBg = 'var(--kb-ai-dot, var(--brand))';
      dotShadow = 'var(--kb-ai-glow, 0 0 6px var(--brand))';
    } else if (gpu.present) {
      label = t('bench.gpu', 'GPU');
      dotBg = 'var(--kb-text-ai)';
      dotShadow = 'var(--kb-ai-glow, 0 0 6px var(--kb-text-ai))';
    }
    topText.textContent = label;
    keepAiRoom(topText, Boolean(npu.present), Boolean(gpu.present));
    if (topDot) {
      topDot.style.background = dotBg;
      topDot.style.boxShadow = dotShadow;
    }
  };

  let _skippedDuringInteract = false;
  const onStats = (stats) => {
    if (!stats) return;
    if (typeof document !== 'undefined' && document.body?.classList?.contains('kb-window-interacting')) {
      _skippedDuringInteract = true;
      return;
    }
    _skippedDuringInteract = false;
    if (widgetsObscured()) return;
    updateTopbarAiPill(stats);
    const container = document.getElementById('desktop-widgets-container');
    if (
      container &&
      (container.style.display === 'none' || container.classList.contains('hidden') || _config?.enabled === false)
    )
      return;

    // CPU
    if (stats.cpu) {
      const cpuVal = stats.cpu.util ?? stats.cpu.load ?? 0;
      const cpuElem = document.getElementById('w-cpu-val');
      const cpuBar = document.getElementById('w-cpu-bar');
      if (cpuElem) cpuElem.textContent = `${cpuVal}%`;
      if (cpuBar) cpuBar.style.width = `${Math.min(100, Math.max(0, cpuVal))}%`;
    }

    // RAM
    if (stats.mem) {
      const ramPct = stats.mem.pct ?? stats.mem.percent ?? 0;
      const ramElem = document.getElementById('w-ram-val');
      const ramBar = document.getElementById('w-ram-bar');
      if (ramElem) ramElem.textContent = `${ramPct}%`;
      if (ramBar) ramBar.style.width = `${Math.min(100, Math.max(0, ramPct))}%`;
    }

    // Network IO
    if (stats.net) {
      const elRx = document.getElementById('w-net-rx');
      const elTx = document.getElementById('w-net-tx');
      const elIface = document.getElementById('w-net-iface');

      const rxText = stats.net.rx ?? (stats.net.rx_rate !== undefined ? formatSpeed(stats.net.rx_rate) : '0 B/s');
      const txText = stats.net.tx ?? (stats.net.tx_rate !== undefined ? formatSpeed(stats.net.tx_rate) : '0 B/s');

      if (elRx) elRx.textContent = rxText;
      if (elTx) elTx.textContent = txText;
      if (elIface && stats.net.iface) {
        elIface.textContent = ifaceWord(stats.net.iface);
      }
    }

    // Storage Pool
    if (stats.storage) {
      const elVal = document.getElementById('w-storage-val');
      const elBar = document.getElementById('w-storage-bar');
      const elStatus = document.getElementById('w-storage-status');
      if (elVal) elVal.textContent = `${stats.storage.used} / ${stats.storage.total}`;
      if (elBar) elBar.style.width = `${Math.min(100, Math.max(0, stats.storage.pct || 0))}%`;
      if (elStatus && stats.unraid) {
        elStatus.textContent = poolStateWord(stats.unraid.state);
      }
    }

    // Host & Uptime
    if (stats.name || stats.uptime) {
      const elHost = document.getElementById('w-host-name');
      const elUptime = document.getElementById('w-host-uptime');
      if (elHost && stats.name) elHost.textContent = stats.name;
      if (elUptime && stats.uptime) elUptime.textContent = stats.uptime;
    }

    // Drive Thermals Heatmap
    const driveGrid = document.getElementById('w-drive-temp-grid');
    const driveSummary = document.getElementById('w-drive-temp-summary');
    if (driveGrid && stats.disks && Array.isArray(stats.disks)) {
      const disks = stats.disks;
      let activeCount = 0;
      const sigParts = new Array(disks.length);
      for (let i = 0; i < disks.length; i++) {
        const d = disks[i];
        const isStandby = Boolean(d.standby || d.temp === null || d.temp === undefined);
        if (!isStandby) activeCount += 1;
        sigParts[i] = `${d.bay ?? ''}|${d.name || ''}|${isStandby ? 1 : 0}|${d.temp ?? ''}`;
      }
      const nextSig = sigParts.join(';');
      const countChanged = disks.length !== _lastDriveCount;
      const needsDomWrite = nextSig !== _lastDriveGridSig || (disks.length > 0 && driveGrid.childElementCount === 0);

      if (needsDomWrite) {
        _lastDriveGridSig = nextSig;
        if (driveSummary) {
          driveSummary.textContent = `${activeCount}/${disks.length} Active`;
        }
        driveGrid.innerHTML = disks
          .map((d, idx) => {
            const bayLabel = d.bay !== undefined ? `Bay ${d.bay}` : d.name || `Disk ${idx + 1}`;
            const isStandby = d.standby || d.temp === null || d.temp === undefined;
            const tempText = isStandby ? 'SLEEP' : `${d.temp}°C`;
            const tempClass = isStandby
              ? 'temp-standby'
              : d.temp >= 45
                ? 'temp-hot'
                : d.temp >= 35
                  ? 'temp-warm'
                  : 'temp-cool';
            return `
          <div class="drive-temp-cell ${tempClass}" title="${escapeHtml(d.name || '')} - ${tempText}">
            <span class="drive-temp-bay">${escapeHtml(bayLabel)}</span>
            <span class="drive-temp-val">${tempText}</span>
          </div>
        `;
          })
          .join('');
      }

      // Drop the boot placeholder style once real data arrives, and measure height inside RAF only on count change.
      document.getElementById('kiboto-tall-early-style')?.remove();
      if (countChanged) {
        _lastDriveCount = disks.length;
        const measureHeight = () => {
          _driveMeasureRaf = 0;
          const el = document.getElementById('w-drive-temp-grid');
          if (!el) return;
          const tall = el.offsetParent ? el.offsetHeight : -1;
          if (tall >= 0 && tall !== _driveGridTall) {
            _driveGridTall = tall;
            KibotoEventBus.emit('boot:tall', { id: 'w-drive-temp-grid', px: tall });
          }
        };
        if (_driveMeasureRaf && typeof cancelAnimationFrame === 'function') {
          cancelAnimationFrame(_driveMeasureRaf);
        }
        if (typeof requestAnimationFrame === 'function') {
          _driveMeasureRaf = requestAnimationFrame(measureHeight);
        } else {
          measureHeight();
        }
      }
    }

    // Network Throughput Dial
    const netDialArc = document.getElementById('w-net-dial-arc');
    const netDialPct = document.getElementById('w-net-dial-pct');
    const netDialRx = document.getElementById('w-net-dial-rx');
    const netDialTx = document.getElementById('w-net-dial-tx');
    const netDialSpeed = document.getElementById('w-net-dial-speed');
    if (stats.net) {
      const rxRate = stats.net.rx_rate || 0;
      const txRate = stats.net.tx_rate || 0;
      // the negotiated speed of the ports the traffic is counted on; unknown (a virtual card that
      // does not say) shows no chip (an empty dash said nothing) and the dial measures against 1 Gbit/s
      const knownSpeed = Number(stats.net.link_speed_mbps) || 0;
      const linkSpeedMbps = knownSpeed || 1000;
      if (netDialSpeed) {
        netDialSpeed.hidden = !knownSpeed;
        netDialSpeed.textContent = !knownSpeed
          ? ''
          : knownSpeed >= 1000
            ? `${formatNumber(knownSpeed / 1000, { maximumFractionDigits: 1 })}G`
            : `${knownSpeed}M`;
      }
      if (netDialRx) netDialRx.textContent = formatSpeed(rxRate);
      if (netDialTx) netDialTx.textContent = formatSpeed(txRate);

      const maxBytesSec = (linkSpeedMbps * 1000 * 1000) / 8;
      const combinedRate = rxRate + txRate;
      const pct = Math.min(100, Math.round((combinedRate / Math.max(1, maxBytesSec)) * 100));
      if (netDialArc) {
        netDialArc.setAttribute('stroke-dasharray', `${pct}, 100`);
      }
      if (netDialPct) {
        netDialPct.textContent = `${pct}%`;
      }
    }

    // UPS Power Gauge
    const upsBattery = document.getElementById('w-ups-battery');
    const upsBar = document.getElementById('w-ups-bar');
    const upsLoad = document.getElementById('w-ups-load');
    const upsRuntime = document.getElementById('w-ups-runtime');
    const upsBadge = document.getElementById('w-ups-badge');
    if (stats.ups) {
      const charge = stats.ups.battery_charge_pct ?? stats.ups.battery_charge ?? stats.ups.charge ?? null; // unknown is not 100 % (SET-15)
      const loadW =
        stats.ups.power_watts ??
        stats.ups.load_wattage ??
        (stats.ups.load_pct != null
          ? `${stats.ups.load_pct}%`
          : stats.ups.load_percent
            ? `${stats.ups.load_percent}%`
            : '-- W');
      const runtimeMin =
        stats.ups.time_left_min != null
          ? Math.round(stats.ups.time_left_min)
          : stats.ups.runtime_seconds
            ? Math.round(stats.ups.runtime_seconds / 60)
            : '--';
      const status = stats.ups.status || '';

      if (upsBattery) upsBattery.textContent = charge != null ? `${charge}%` : '--%';
      if (upsBar) {
        upsBar.style.width = `${charge != null ? Math.min(100, Math.max(0, charge)) : 0}%`;
        upsBar.style.background =
          charge == null
            ? 'var(--muted, #8a9a9c)'
            : charge < 20
              ? 'var(--err, #eb5757)'
              : charge < 50
                ? 'var(--warn, #f5a623)'
                : 'var(--ok2, #33cdb8)';
      }
      if (upsLoad) upsLoad.textContent = typeof loadW === 'number' ? `${loadW} W` : String(loadW);
      if (upsRuntime) upsRuntime.textContent = `${runtimeMin} min`;
      if (upsBadge) {
        upsBadge.textContent =
          status.includes('OB') || status.includes('BATT')
            ? t('wid.ups_on_batt', 'ON BATT')
            : t('wid.ups_online', 'ONLINE');
        upsBadge.style.color = status.includes('OB') ? 'var(--warn, #f5a623)' : 'var(--ok2, #33cdb8)';
      }

      const wUpsGauge = document.getElementById('widget-ups-gauge');
      if (wUpsGauge && !wUpsGauge.dataset.boundClick) {
        wUpsGauge.dataset.boundClick = '1';
        wUpsGauge.style.cursor = 'pointer';
        wUpsGauge.title = t('ui.click_to_open_power_battery', 'Open Power');
        wUpsGauge.setAttribute('data-i18n-title', 'ui.click_to_open_power_battery');
        wUpsGauge.addEventListener('click', (e) => {
          if (
            /** @type {HTMLElement} */ (e.target).closest('.widget-handle') ||
            /** @type {HTMLElement} */ (e.target).closest('.widget-close') ||
            /** @type {HTMLElement} */ (e.target).closest('button')
          )
            return;
          if (typeof window.openManagementWindow === 'function') {
            window.openManagementWindow('mgmt-sec-ups');
          }
        });
      }
    }

    // AI Accelerator (NPU + GPU Dual Real-Time Gauges)
    const npuArc = document.getElementById('w-ai-npu-arc');
    const npuVal = document.getElementById('w-ai-npu-val');
    const npuFreq = document.getElementById('w-ai-npu-freq');
    const npuState = document.getElementById('w-ai-npu-state');

    const gpuArc = document.getElementById('w-ai-gpu-arc');
    const gpuVal = document.getElementById('w-ai-gpu-val');
    const gpuFreq = document.getElementById('w-ai-gpu-freq');
    const gpuState = document.getElementById('w-ai-gpu-state');
    const gpuName = document.getElementById('w-ai-gpu-name');

    const aiBadge = document.getElementById('w-ai-accel-badge');
    const aiEngineStatus = document.getElementById('w-ai-engine-status');

    if (stats.npu || stats.gpu) {
      const npu = stats.npu || {};
      const gpu = stats.gpu || {};

      // Measured busy time only; null means the driver can't report it (shown as "–")
      const npuKnown = typeof npu.util_pct === 'number';
      const gpuKnown = typeof gpu.util_pct === 'number';
      const nUtil = npuKnown ? Math.min(100, Math.max(0, Math.round(npu.util_pct))) : 0;
      const gUtil = gpuKnown ? Math.min(100, Math.max(0, Math.round(gpu.util_pct))) : 0;

      if (npuArc) npuArc.setAttribute('stroke-dasharray', `${nUtil}, 100`);
      if (npuVal) npuVal.textContent = npuKnown ? `${nUtil}%` : '–';
      if (npuFreq) {
        const curF = npu.cur_freq_mhz || 0;
        npuFreq.textContent = curF > 0 ? `${curF} MHz` : npu.present ? '0 MHz' : 'N/A';
      }
      if (npuState) {
        if (!npu.present) {
          npuState.textContent = t('ui.none', 'None');
          npuState.className = 'ai-metric-pill';
        } else if (npu.usable === false) {
          npuState.textContent = t('wai.not_used', 'Not used');
          npuState.className = 'ai-metric-pill';
        } else if (
          nUtil > 5 ||
          (npu.cur_freq_mhz && npu.cur_freq_mhz > 400) ||
          npu.power_state === 'D0' ||
          npu.inference_active ||
          (stats.ai_active && stats.ai_accelerator === 'npu')
        ) {
          npuState.textContent = t('ui.active_3w', 'Active');
          npuState.className = 'ai-metric-pill active-npu';
        } else {
          npuState.textContent = t('ui.d3_sleep', 'D3 sleep');
          npuState.className = 'ai-metric-pill sleep';
        }
      }

      if (gpuArc) gpuArc.setAttribute('stroke-dasharray', `${gUtil}, 100`);
      if (gpuVal) gpuVal.textContent = gpuKnown ? `${gUtil}%` : '–';
      if (gpuFreq) {
        const curG = gpu.cur_freq_mhz || 0;
        gpuFreq.textContent = curG > 0 ? `${curG} MHz` : gpu.present ? '0 MHz' : 'N/A';
      }
      if (gpuName) gpuName.textContent = gpu.short_name || 'GPU';
      if (gpuState) {
        if (!gpu.present) {
          gpuState.textContent = t('ui.none', 'None');
          gpuState.className = 'ai-metric-pill';
        } else if (gpu.usable === false) {
          gpuState.textContent = t('wai.not_used', 'Not used');
          gpuState.className = 'ai-metric-pill';
        } else if (
          gUtil > 5 ||
          (gpu.cur_freq_mhz && gpu.cur_freq_mhz > 600) ||
          gpu.inference_active ||
          (stats.ai_active && (stats.ai_accelerator === 'gpu' || stats.ai_accelerator === 'arc'))
        ) {
          gpuState.textContent = t('vm.compute', 'Compute');
          gpuState.className = 'ai-metric-pill active-gpu';
        } else {
          gpuState.textContent = t('common.standby', 'Standby');
          gpuState.className = 'ai-metric-pill sleep';
        }
      }

      if (aiBadge) {
        if (nUtil > 0 && gUtil > 0) {
          aiBadge.textContent = t('wai.dual', 'DUAL RUN');
          aiBadge.style.color = 'var(--brand, #33cdb8)';
        } else if (nUtil > 0 || (stats.ai_active && stats.ai_accelerator === 'npu')) {
          aiBadge.textContent = t('wai.npu', 'NPU RUN');
          aiBadge.style.color = 'var(--brand, #33cdb8)';
        } else if (
          gUtil > 0 ||
          (stats.ai_active && (stats.ai_accelerator === 'gpu' || stats.ai_accelerator === 'arc'))
        ) {
          aiBadge.textContent = t('wai.gpu', 'GPU RUN');
          aiBadge.style.color = 'var(--kb-text-ai)';
        } else if (npu.present && gpu.present) {
          aiBadge.textContent = t('wai.both_ready', 'NPU + GPU');
          aiBadge.style.color = 'var(--ok2, #33cdb8)';
        } else if (npu.present) {
          aiBadge.textContent = 'NPU';
          aiBadge.style.color = 'var(--brand, #33cdb8)';
        } else if (gpu.present) {
          aiBadge.textContent = t('bench.gpu', 'GPU');
          aiBadge.style.color = 'var(--kb-text-ai)';
        } else {
          aiBadge.textContent = t('wai.cpu_only', 'CPU ONLY');
          aiBadge.style.color = 'var(--muted)';
        }
      }

      if (aiEngineStatus) {
        let statusKey;
        let statusMarkup;
        if (nUtil > 0 || (stats.ai_active && stats.ai_accelerator === 'npu')) {
          const text = t('wai.npu_active', 'Intel AI Boost NPU active');
          statusKey = `npu:${text}`;
          statusMarkup =
            '<span class="ai-status-dot active"></span> <strong style="color:var(--lt-ink-brand, var(--brand, #33cdb8));">' +
            escapeHtml(text) +
            '</strong>';
        } else if (
          gUtil > 0 ||
          (stats.ai_active && (stats.ai_accelerator === 'gpu' || stats.ai_accelerator === 'arc'))
        ) {
          const text = t('wai.gpu_active_named', '{name} active', { name: gpu.short_name || 'GPU' });
          statusKey = `gpu:${text}`;
          statusMarkup =
            '<span class="ai-status-dot active-gpu"></span> <strong style="color:var(--kb-text-ai);">' +
            escapeHtml(text) +
            '</strong>';
        } else if (npu.present && gpu.present) {
          const text = t('wai.hybrid', 'NPU and GPU ready');
          statusKey = `hybrid:${text}`;
          statusMarkup = '<span class="ai-status-dot standby"></span> <span>' + escapeHtml(text) + '</span>';
        } else {
          const text = t('wai.neural_ready', 'Neural engine ready');
          statusKey = `ready:${text}`;
          statusMarkup = '<span class="ai-status-dot standby"></span> <span>' + escapeHtml(text) + '</span>';
        }
        if (aiEngineStatus.dataset.aiStatusKey !== statusKey) {
          aiEngineStatus.dataset.aiStatusKey = statusKey;
          aiEngineStatus.innerHTML = statusMarkup;
        }
      }

      // Live Re-indexing Progress Strip in AI Accelerator Desktop Widget
      const wReindexStrip = document.getElementById('w-ai-reindex-strip');
      const wReindexChunks = document.getElementById('w-ai-reindex-chunks');
      const wReindexEta = document.getElementById('w-ai-reindex-eta');
      const wReindexPct = document.getElementById('w-ai-reindex-pct');
      const wReindexBar = document.getElementById('w-ai-reindex-bar');

      const reindex = stats.reindex_status;
      if (reindex && reindex.status === 'running' && reindex.total > 0 && reindex.completed < reindex.total) {
        const pct = reindex.percentage ?? Math.round((reindex.completed / reindex.total) * 100);
        const etaSec = reindex.eta_sec || 0;
        let etaText = 'ETA: --';
        if (etaSec > 0) {
          if (etaSec < 60) {
            etaText = `ETA: ${Math.round(etaSec)}s`;
          } else if (etaSec < 3600) {
            const mins = Math.floor(etaSec / 60);
            etaText = `ETA: ${mins}m`;
          } else {
            const hrs = Math.floor(etaSec / 3600);
            const mins = Math.round((etaSec % 3600) / 60);
            etaText = `ETA: ${hrs}h ${mins}m`;
          }
        }

        if (wReindexStrip) {
          wReindexStrip.style.display = 'block';
          if (wReindexBar) wReindexBar.style.width = `${pct}%`;
          if (wReindexPct) wReindexPct.textContent = `${pct}%`;
          if (wReindexChunks)
            wReindexChunks.textContent = `${formatNumber(reindex.completed || 0)} / ${formatNumber(reindex.total || 0)}`;
          if (wReindexEta) wReindexEta.textContent = etaText;
          if (!wReindexStrip.dataset.bound) {
            wReindexStrip.dataset.bound = '1';
            wReindexStrip.addEventListener('click', (e) => {
              e.stopPropagation();
              if (typeof window.openManagementWindow === 'function') {
                window.openManagementWindow('mgmt-sec-ai', 'mgmt-pane-ai-index');
              }
            });
          }
        }
      } else if (wReindexStrip) {
        wReindexStrip.style.display = 'none';
      }
    }
  };
  const drawStats = (stats) => {
    onStats(stats);
    if (stats) {
      startedUp();
      keepNumbers(stats);
    }
  };
  KibotoEventBus.on('stats:updated', drawStats);
  _activeDrawStats = drawStats;
  _activeTopbarAiUpdate = updateTopbarAiPill;
  if (!_resumeHooksInstalled && typeof document !== 'undefined') {
    _resumeHooksInstalled = true;
    const refreshVisible = () => {
      if (widgetsObscured()) return;
      if (_config?.widgets?.clock !== false) updateClock();
      if (state.latestStats && _activeDrawStats) _activeDrawStats(state.latestStats);
    };
    const onLangChanged = () => {
      _aiHwHint = '';
      const topText = document.getElementById('topbar-ai-accel-text');
      if (topText) delete topText.dataset.aiDetailed;
      if (state.latestStats && _activeTopbarAiUpdate) _activeTopbarAiUpdate(state.latestStats);
    };
    const resetTopbarAi = (clearText) => {
      _aiHwHint = '';
      const topText = document.getElementById('topbar-ai-accel-text');
      if (topText) {
        delete topText.dataset.aiDetailed;
        delete topText.dataset.aiReindexing;
        if (clearText) topText.textContent = '—';
      }
    };
    document.addEventListener('visibilitychange', refreshVisible);
    KibotoEventBus.on('phone:home-visible', refreshVisible);
    KibotoEventBus.on('auth:unlocked', refreshVisible);
    KibotoEventBus.on('auth:login', refreshVisible);
    KibotoEventBus.on('window:state-changed', refreshVisible);
    KibotoEventBus.on('screensaver:deactivated', refreshVisible);
    if (typeof window !== 'undefined') {
      window.addEventListener('kiboto:lang-changed', () => {
        resetClockCache();
        onLangChanged();
      });
    }
    KibotoEventBus.on('window:interact', (d) => {
      if ((!d || d.active === false) && _skippedDuringInteract) {
        _skippedDuringInteract = false;
        refreshVisible();
      }
    });
    KibotoEventBus.on('auth:logout', () => resetTopbarAi(true));
    KibotoEventBus.on('session:user', () => resetTopbarAi(false));
  }
  // this module loads after the page: the first numbers may have come before it listened, and are sent
  // again only when they change, so the ones already here are drawn now; without any yet, the ones
  // this tab drew last (a refresh), until the live ones come
  if (state.latestStats) drawStats(state.latestStats);
  else {
    const last = lastNumbers();
    if (last) onStats(last);
  }
}

let _resumeHooksInstalled = false;
let _activeDrawStats = null;
let _activeTopbarAiUpdate = null;
let _aiHwHint = '';
let _aiRoom = { key: '', px: 0 };

/**
 * The AI pill's short label keeps the room of the widest one this machine can show ("NPU + GPU" while
 * idle, "GPU RUN" while the graphics chip works): the top bar's pills sit at its right edge, so a label
 * that shrank or grew moved every pill and button left of it, back and forth with the chips' load. The
 * room goes to the start-up hints, so a refresh has it from the first frame (boot-hints.js).
 * @param {HTMLElement} el
 * @param {boolean} npu
 * @param {boolean} gpu
 */
function keepAiRoom(el, npu, gpu) {
  const labels =
    npu && gpu
      ? [t('wai.both_ready', 'NPU + GPU'), t('wai.npu', 'NPU RUN'), t('wai.gpu', 'GPU RUN'), t('wai.dual', 'DUAL RUN')]
      : npu
        ? ['NPU', t('wai.npu', 'NPU RUN')]
        : gpu
          ? [t('bench.gpu', 'GPU'), t('wai.gpu', 'GPU RUN')]
          : ['CPU'];
  const key = labels.join('|');
  if (_aiRoom.key !== key || !_aiRoom.px) {
    // measured in the pill, in the label's own type (it is bold), out of sight
    const probe = document.createElement(el.tagName);
    probe.className = el.className;
    probe.style.cssText = 'position:absolute;visibility:hidden;white-space:nowrap;left:-9999px;top:0';
    (el.parentElement || document.body).appendChild(probe);
    let px = 0;
    for (const l of labels) {
      probe.textContent = l;
      px = Math.max(px, probe.getBoundingClientRect().width);
    }
    probe.remove();
    _aiRoom = { key, px: Math.ceil(px) };
    if (_aiRoom.px) KibotoEventBus.emit('boot:ai-room', _aiRoom.px);
  }
  if (_aiRoom.px) el.style.minWidth = `${_aiRoom.px}px`;
}

// The numbers the widgets read, kept in this tab only (sessionStorage) for the person signed in, so a
// refresh shows them at once; at most 10 minutes old, and forgotten at every sign-in and sign-out and
// when the session runs out (forgetNumbers in api.js)
const NUMBERS = 'kiboto_last_numbers:'; // gitleaks:allow (a storage key name)
const NUMBERS_READ = [
  'cpu',
  'mem',
  'net',
  'storage',
  'unraid',
  'disks',
  'ups',
  'npu',
  'gpu',
  'ai_accelerator',
  'ai_active',
  'name',
  'uptime',
];
const NUMBERS_FRESH_MS = 10 * 60 * 1000;
let _numbersAt = 0;

function numbersKey() {
  try {
    const owner = localStorage.getItem('kiboto_desktop_owner');
    return owner ? NUMBERS + owner : '';
  } catch {
    return '';
  }
}

/** Keeps the widgets' numbers in this tab, every 5 s at most. */
export function keepNumbers(stats, now = Date.now()) {
  const key = numbersKey();
  if (!key || Math.abs(now - _numbersAt) < 5000) return;
  _numbersAt = now;
  const s = Object.fromEntries(NUMBERS_READ.filter((k) => stats[k] != null).map((k) => [k, stats[k]]));
  try {
    sessionStorage.setItem(key, JSON.stringify({ at: now, s }));
  } catch {
    /* storage full or off: the next refresh starts from dashes */
  }
}

/** The numbers this tab kept for the person signed in, when at most 10 minutes old and the desktop
 *  is not locked (index.html marks it while the lock screen is up); else null. */
export function lastNumbers(now = Date.now()) {
  const key = numbersKey();
  if (document.documentElement.classList.contains('is-desktop-locked')) return null;
  try {
    const kept = key && JSON.parse(sessionStorage.getItem(key) || 'null');
    return kept && kept.s && now >= kept.at && now - kept.at <= NUMBERS_FRESH_MS ? kept.s : null;
  } catch {
    return null;
  }
}

/** The first numbers are drawn: from the frame after, the desktop may animate again (boot-hints.js sets
 *  kb-booting while it starts, so bars take their first value at once instead of growing from 0). */
export function startedUp(root = document.documentElement) {
  if (!root.classList.contains('kb-booting')) return;
  requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove('kb-booting')));
}

/* =========================================================================
   Timezone & Clock Modal Logic
   ========================================================================= */

/** The one time-zone control (UX-25): the person's own clock, kept on their account so every
 *  device shows it. The server's zone and the front screen's clock are the NAS's, set once under
 *  System › Date and time (setui-b): an administrator's own clock no longer moves them. */
export function applyClockEverywhere(tz, format) {
  const zone = resolveZone(tz);
  const fmt = format === '12' ? '12' : '24';
  const saved = savePersonZone(tz, fmt);
  KibotoEventBus.emit('clock:changed', { zone, format: fmt });
  return saved;
}

/** The person's clock from their account, so a new device shows their zone; a zone chosen in
 *  this browser before accounts kept it is moved onto the account once. */
export function applyPersonClock(prefs) {
  const cfg = _config || loadWidgetConfig();
  const p = prefs || {};
  setClockPrefs(resolveZone(p.timezone || cfg.clockTimezone), p.clock_format || cfg.clockFormat); // every date on screen (NUX-10)
  if (!p.timezone) {
    if (cfg.clockTimezone && cfg.clockTimezone !== 'auto') savePersonZone(cfg.clockTimezone, cfg.clockFormat);
    return;
  }
  const next = {};
  if (p.timezone !== cfg.clockTimezone) next.clockTimezone = p.timezone;
  if ((p.clock_format === '12' || p.clock_format === '24') && p.clock_format !== cfg.clockFormat)
    next.clockFormat = p.clock_format;
  if (!Object.keys(next).length) return;
  const merged = saveWidgetConfig(next);
  updateClock();
  KibotoEventBus.emit('clock:changed', { zone: resolveZone(merged.clockTimezone), format: merged.clockFormat || '24' });
}
KibotoEventBus.on?.('session:user', (user) => applyPersonClock(user && user.preferences));
import('./session.js') // signed in before this module loaded
  .then((m) => {
    const user = m.getCurrentUser();
    if (user) applyPersonClock(user.preferences);
  })
  .catch(() => {});

export async function openTimezoneModal() {
  if (typeof window.openManagementWindow === 'function') {
    window.openManagementWindow('mgmt-sec-system-group', 'mgmt-pane-language'); // Settings since APP-C
  }
  // The pop-up is part of Mission Control's markup, inserted when first needed (FE-04)
  let modal = document.getElementById('modal-clock-timezone');
  if (!modal) {
    await ensureManagementDom();
    modal = document.getElementById('modal-clock-timezone');
  }
  if (!modal) return;

  setupTimezoneModalEvents();

  const cfg = _config || loadWidgetConfig();
  _tempSelectedTz = cfg.clockTimezone || 'auto';
  _tempSelectedFormat = cfg.clockFormat || state.clockFormat || '24';
  _tzSearchQuery = '';
  _tzActiveRegion = 'all';

  modal.classList.add('open');
  if (modal.classList.contains('smart-modal-backdrop') || modal.style.display === 'none') {
    modal.style.display = 'flex';
  }

  const searchInput = /** @type {HTMLInputElement} */ (document.getElementById('tz-search-input'));
  if (searchInput) searchInput.value = '';

  const pills = document.querySelectorAll('.tz-region-pill');
  pills.forEach((p) => p.classList.toggle('active', p.dataset.region === 'all'));

  updateTzModalPreview();
  renderTimezoneList();

  if (_tzPreviewTimer) clearInterval(_tzPreviewTimer);
  _tzPreviewTimer = setInterval(updateTzModalPreview, 1000);
}
window.openTimezoneModal = openTimezoneModal;

export function initTimezoneControls() {
  const modal = document.getElementById('modal-clock-timezone');
  if (!modal) return;

  setupTimezoneModalEvents();

  const cfg = _config || loadWidgetConfig();
  _tempSelectedTz = cfg.clockTimezone || 'auto';
  _tempSelectedFormat = cfg.clockFormat || state.clockFormat || '24';
  _tzSearchQuery = '';
  _tzActiveRegion = 'all';

  const searchInput = /** @type {HTMLInputElement} */ (document.getElementById('tz-search-input'));
  if (searchInput) searchInput.value = '';

  const pills = document.querySelectorAll('.tz-region-pill');
  pills.forEach((p) => p.classList.toggle('active', p.dataset.region === 'all'));

  updateTzModalPreview();
  renderTimezoneList();

  if (_tzPreviewTimer) clearInterval(_tzPreviewTimer);
  _tzPreviewTimer = setInterval(updateTzModalPreview, 1000);
}
window.initTimezoneControls = initTimezoneControls;

export function closeTimezoneModal() {
  clearTzSearchTimer();
  const modal = document.getElementById('modal-clock-timezone');
  if (modal) {
    modal.classList.remove('open');
    if (modal.classList.contains('smart-modal-backdrop')) {
      modal.style.display = 'none';
    }
  }
  if (_tzPreviewTimer) {
    clearInterval(_tzPreviewTimer);
    _tzPreviewTimer = null;
  }
}
window.closeTimezoneModal = closeTimezoneModal;

export function updateTzModalPreview() {
  const timeEl = document.getElementById('modal-tz-preview-time');
  const secEl = document.getElementById('modal-tz-preview-sec');
  const ampmEl = document.getElementById('modal-tz-preview-ampm');
  const dateEl = document.getElementById('modal-tz-preview-date');
  const activePill = document.getElementById('modal-tz-active-pill');
  if (!timeEl) return;

  const now = new Date();
  const tz = _tempSelectedTz;
  const fmt12 = _tempSelectedFormat === '12';

  let hoursStr = '';
  let minutes = '';
  let seconds = '';
  let ampm = '';
  let tzAbbr = '';

  try {
    /** @type {Intl.DateTimeFormatOptions} */ const opts = {
      hour: 'numeric',
      minute: 'numeric',
      second: 'numeric',
      hour12: fmt12,
    };
    if (tz && tz !== 'auto') opts.timeZone = tz;
    const parts = new Intl.DateTimeFormat('en-US', opts).formatToParts(now);
    for (const part of parts) {
      if (part.type === 'hour') hoursStr = part.value.padStart(2, '0');
      else if (part.type === 'minute') minutes = part.value.padStart(2, '0');
      else if (part.type === 'second') seconds = part.value.padStart(2, '0');
      else if (part.type === 'dayPeriod') ampm = part.value.toUpperCase();
    }
    if (fmt12 && hoursStr.startsWith('0')) {
      hoursStr = hoursStr.replace(/^0/, '');
    }
    if (tz && tz !== 'auto') {
      const tzPart = new Intl.DateTimeFormat('en-US', { timeZone: tz, timeZoneName: 'short' })
        .formatToParts(now)
        .find((p) => p.type === 'timeZoneName');
      if (tzPart) tzAbbr = tzPart.value;
    }
  } catch (e) {
    let hours = now.getHours();
    minutes = String(now.getMinutes()).padStart(2, '0');
    seconds = String(now.getSeconds()).padStart(2, '0');
    if (fmt12) {
      ampm = hours >= 12 ? 'PM' : 'AM';
      hours = hours % 12 || 12;
    }
    hoursStr = fmt12 ? String(hours) : String(hours).padStart(2, '0');
  }

  timeEl.textContent = `${hoursStr}:${minutes}`;
  if (secEl) secEl.textContent = `:${seconds}`;
  if (ampmEl) ampmEl.textContent = ampm;

  if (dateEl) {
    try {
      /** @type {Intl.DateTimeFormatOptions} */ const dateOpts = {
        weekday: 'long',
        month: 'short',
        day: 'numeric',
        year: 'numeric',
      };
      if (tz && tz !== 'auto') dateOpts.timeZone = tz;
      dateEl.textContent = formatDate(now, dateOpts);
    } catch (e) {
      dateEl.textContent = now.toDateString();
    }
  }

  if (activePill) {
    if (tz === 'auto') {
      const localTz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'System Local';
      activePill.textContent = t('tz.local_pill', 'Local time ({zone})', { zone: localTz });
    } else {
      activePill.textContent = `${tz} ${tzAbbr ? '(' + tzAbbr + ')' : ''}`;
    }
  }

  const btn12 = document.getElementById('btn-tz-fmt-12');
  const btn24 = document.getElementById('btn-tz-fmt-24');
  if (btn12 && btn24) {
    btn12.classList.toggle('active', fmt12);
    btn24.classList.toggle('active', !fmt12);
    btn12.setAttribute('aria-checked', fmt12 ? 'true' : 'false');
    btn24.setAttribute('aria-checked', fmt12 ? 'false' : 'true');
  }
}

export function renderTimezoneList() {
  const container = document.getElementById('tz-items-list');
  if (!container) return;

  const q = (_tzSearchQuery || '').toLowerCase().trim();
  const region = _tzActiveRegion || 'all';

  let filtered = zoneCatalog(currentLocale()).filter((tz) => {
    if (region !== 'all' && tz.region !== region) return false;
    if (q) {
      const matchName = tz.name.toLowerCase().includes(q);
      const matchId = tz.id.toLowerCase().includes(q);
      const matchCountry = tz.country.toLowerCase().includes(q);
      if (!matchName && !matchId && !matchCountry) return false;
    }
    return true;
  });

  const now = new Date();
  const is12H = _tempSelectedFormat === '12';

  let html = '';
  // Auto item at top
  const isAutoSelected = _tempSelectedTz === 'auto';
  const localIana = Intl.DateTimeFormat().resolvedOptions().timeZone || 'System Local';
  html += `
    <div class="tz-item-row ${isAutoSelected ? 'selected' : ''}" data-tz-id="auto" role="option" id="tz-opt-auto" aria-selected="${isAutoSelected}">
      <div class="tzl-main">
        <span class="tzl-icon">📍</span>
        <div>
          <div class="tzl-name">${escapeHtml(t('tz.auto', "This device's time zone (automatic)"))}</div>
          <div class="tzl-sub">${escapeHtml(localIana)}</div>
        </div>
      </div>
      <div class="tzl-side">
        <span class="tzl-time">${isAutoSelected ? `✓ ${escapeHtml(t('tz.active', 'In use'))}` : ''}</span>
      </div>
    </div>
  `;

  filtered.forEach((tz) => {
    const isSelected = _tempSelectedTz === tz.id;
    let timeStr = '--:--';
    let tzAbbr = '';
    try {
      /** @type {Intl.DateTimeFormatOptions} */ const opts = {
        hour: 'numeric',
        minute: 'numeric',
        hour12: is12H,
        timeZone: tz.id,
      };
      timeStr = new Intl.DateTimeFormat(currentLocale(), opts).format(now);
      const tzPart = new Intl.DateTimeFormat(currentLocale(), { timeZone: tz.id, timeZoneName: 'short' })
        .formatToParts(now)
        .find((p) => p.type === 'timeZoneName');
      if (tzPart) tzAbbr = tzPart.value;
    } catch (e) {}

    html += `
      <div class="tz-item-row ${isSelected ? 'selected' : ''}" data-tz-id="${escapeHtml(tz.id)}" role="option" id="tz-opt-${escapeHtml(tz.id.replace(/[^A-Za-z0-9_-]/g, '-'))}" aria-selected="${isSelected}">
        <div class="tzl-main">
          <span class="tzl-icon">🌐</span>
          <div>
            <div class="tzl-name">${escapeHtml(tz.name)}</div>
            <div class="tzl-sub">${escapeHtml(tz.id)} • ${escapeHtml(tz.country)}</div>
          </div>
        </div>
        <div class="tzl-main">
          <span class="tzl-offset">${escapeHtml(tzAbbr)}</span>
          <span style="font-size: var(--kb-fs-xs); font-weight: 700; font-family: var(--font-mono, monospace); color: ${isSelected ? 'var(--lt-ink-brand, var(--brand, #33cdb8))' : 'var(--kb-text)'};">${escapeHtml(timeStr)}</span>
          <span class="tzl-check">${isSelected ? '✓' : ''}</span>
        </div>
      </div>
    `;
  });

  if (!filtered.length && q) {
    html = `<div class="tzl-empty">${escapeHtml(t('tz.no_match', 'No time zone matches "{q}".', { q }))}</div>`;
  }

  container.innerHTML = html;
  const chosen = container.querySelector('.tz-item-row.selected');
  if (chosen) container.setAttribute('aria-activedescendant', chosen.id);
  else container.removeAttribute('aria-activedescendant');
}

/** Arrow keys, Home and End move through the list; Enter or Space picks (NUX-8). */
export function onTimezoneListKey(e) {
  const list = /** @type {HTMLElement} */ (e.currentTarget);
  const rows = /** @type {HTMLElement[]} */ ([...list.querySelectorAll('.tz-item-row[role="option"]')]);
  if (!rows.length) return;
  const cur = rows.findIndex((r) => r.id === list.getAttribute('aria-activedescendant'));
  let next = cur;
  if (e.key === 'ArrowDown') next = Math.min(rows.length - 1, cur + 1);
  else if (e.key === 'ArrowUp') next = Math.max(0, cur - 1);
  else if (e.key === 'Home') next = 0;
  else if (e.key === 'End') next = rows.length - 1;
  else if (e.key === 'Enter' || e.key === ' ') {
    if (cur >= 0) {
      e.preventDefault();
      _tempSelectedTz = rows[cur].dataset.tzId;
      updateTzModalPreview();
      renderTimezoneList();
    }
    return;
  } else return;
  e.preventDefault();
  rows.forEach((r, i) => r.classList.toggle('kbd-active', i === next));
  list.setAttribute('aria-activedescendant', rows[next].id);
  rows[next].scrollIntoView?.({ block: 'nearest' });
}

/** Undo puts back what is saved: zone, 12/24 h, search and region (NUX-8). */
export function resetTimezoneChoice() {
  clearTzSearchTimer();
  const cfg = _config || loadWidgetConfig();
  _tempSelectedTz = cfg.clockTimezone || 'auto';
  _tempSelectedFormat = cfg.clockFormat || state.clockFormat || '24';
  _tzSearchQuery = '';
  _tzActiveRegion = 'all';
  const searchInput = /** @type {HTMLInputElement | null} */ (document.getElementById('tz-search-input'));
  if (searchInput) searchInput.value = '';
  document
    .querySelectorAll('.tz-region-pill')
    .forEach((p) => p.classList.toggle('active', /** @type {HTMLElement} */ (p).dataset.region === 'all'));
  updateTzModalPreview();
  renderTimezoneList();
}

export function setupTimezoneModalEvents() {
  const modal = document.getElementById('modal-clock-timezone');
  if (!modal || modal.dataset.eventsBound) return;
  modal.dataset.eventsBound = '1';

  const win = modal.querySelector('.smart-modal-window');
  const hdr = modal.querySelector('.smart-modal-header');
  if (win && hdr && typeof makeDraggable === 'function') {
    try {
      makeDraggable(win, hdr);
    } catch (e) {}
  }

  const closeBtn = document.getElementById('modal-clock-tz-close-btn');
  const cancelBtn = document.getElementById('modal-clock-tz-cancel-btn');
  const saveBtn = document.getElementById('modal-clock-tz-save-btn');
  const useBrowserBtn = document.getElementById('btn-tz-use-browser');
  const searchInput = document.getElementById('tz-search-input');
  const customInput = /** @type {HTMLInputElement} */ (document.getElementById('tz-custom-input'));
  const applyCustomBtn = document.getElementById('btn-tz-apply-custom');
  const btn12 = document.getElementById('btn-tz-fmt-12');
  const btn24 = document.getElementById('btn-tz-fmt-24');
  const listContainer = document.getElementById('tz-items-list');

  if (closeBtn) closeBtn.addEventListener('click', closeTimezoneModal);
  if (cancelBtn) cancelBtn.addEventListener('click', resetTimezoneChoice);

  modal.addEventListener('click', (e) => {
    if (e.target === modal) closeTimezoneModal();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && (modal.classList.contains('open') || modal.style.display === 'flex')) {
      closeTimezoneModal();
    }
  });

  if (btn12) {
    btn12.addEventListener('click', () => {
      clearTzSearchTimer();
      _tempSelectedFormat = '12';
      updateTzModalPreview();
      renderTimezoneList();
    });
  }
  if (btn24) {
    btn24.addEventListener('click', () => {
      clearTzSearchTimer();
      _tempSelectedFormat = '24';
      updateTzModalPreview();
      renderTimezoneList();
    });
  }

  if (useBrowserBtn) {
    useBrowserBtn.addEventListener('click', () => {
      clearTzSearchTimer();
      _tempSelectedTz = 'auto';
      updateTzModalPreview();
      renderTimezoneList();
    });
  }

  if (searchInput) {
    searchInput.addEventListener('input', (e) => {
      _tzSearchQuery = /** @type {HTMLInputElement} */ (e.target).value;
      clearTzSearchTimer();
      if (!_tzSearchQuery) {
        renderTimezoneList();
      } else {
        _tzSearchTimer = setTimeout(() => {
          _tzSearchTimer = null;
          renderTimezoneList();
        }, 100);
      }
    });
    searchInput.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown' && listContainer) {
        e.preventDefault();
        if (_tzSearchTimer !== null) {
          clearTzSearchTimer();
          renderTimezoneList();
        }
        listContainer.focus(); // from the search box into the matches
      }
    });
  }

  const pills = document.querySelectorAll('.tz-region-pill');
  pills.forEach((p) => {
    p.addEventListener('click', () => {
      clearTzSearchTimer();
      pills.forEach((el) => el.classList.remove('active'));
      p.classList.add('active');
      _tzActiveRegion = p.dataset.region || 'all';
      renderTimezoneList();
    });
  });

  if (listContainer) {
    listContainer.addEventListener('keydown', onTimezoneListKey);
    listContainer.addEventListener('click', (e) => {
      const row = /** @type {HTMLElement} */ (e.target).closest('.tz-item-row');
      if (!row || !row.dataset.tzId) return;
      _tempSelectedTz = row.dataset.tzId;
      updateTzModalPreview();
      renderTimezoneList();
    });
  }

  if (applyCustomBtn && customInput) {
    applyCustomBtn.addEventListener('click', () => {
      const val = customInput.value.trim();
      if (!val) return;
      try {
        new Intl.DateTimeFormat(undefined, { timeZone: val });
        _tempSelectedTz = val;
        updateTzModalPreview();
        renderTimezoneList();
        showToast(t('toast.selected_custom_timezone', 'Selected custom timezone: {val}', { val: val }), 'info');
      } catch (err) {
        showToast(
          t(
            'toast.invalid_iana_timezone_example_america_toronto',
            'Invalid IANA timezone: "{val}". Example: America/Toronto',
            { val: val }
          ),
          'error'
        );
      }
    });
  }

  if (saveBtn) {
    saveBtn.addEventListener('click', () => {
      saveWidgetConfig({
        clockTimezone: _tempSelectedTz,
        clockFormat: _tempSelectedFormat,
      });
      updateClock();
      applyClockEverywhere(_tempSelectedTz, _tempSelectedFormat);
      const tzName = _tempSelectedTz === 'auto' ? t('tz.local', 'Local time') : _tempSelectedTz;
      const msg = t('tz.updated_toast', 'Timezone updated to {tz}').replace('{tz}', tzName);
      showToast(msg, 'success');
      closeTimezoneModal();
    });
  }
}

/* =========================================================================
   Calendar: the desktop widget's dots, and the way into the Calendar app
   ========================================================================= */

/** The person's items for the widget's month: its dots, and the glance bar under it. */
export async function fetchCalendarEvents(startDate, endDate) {
  try {
    let url = '/api/calendar/events';
    if (startDate && endDate) url += `?start_date=${startDate}&end_date=${endDate}`;
    const data = await api.get(url);
    if (data && Array.isArray(data.events)) {
      _calendarEventsMap = {};
      data.events.forEach((ev) => {
        if (!ev.date) return;
        if (!_calendarEventsMap[ev.date]) _calendarEventsMap[ev.date] = [];
        _calendarEventsMap[ev.date].push(ev);
      });
      renderCalendar();
    }
  } catch (err) {
    console.warn('Failed to fetch calendar events:', err);
  }
}
window.fetchCalendarEvents = fetchCalendarEvents;

/** Opens the Calendar app (D2: its own window, no longer a Settings page), at a day when one is given. */
export function openCalendarModal(initialDateKey) {
  const day = typeof initialDateKey === 'string' ? initialDateKey : '';
  return import('./calendar-app/calendar-app.js')
    .then((m) => m.openCalendarApp({ day }))
    .catch((err) => console.error('Could not open Calendar:', err));
}
