/**
 * Kiboto Settings & Preferences Controller
 * Handles settings drawer, tabs, screen backlight, timezone, hardware buttons, card layout locks, and security credentials.
 */
import { OLD_BACKUP_MAGIC, OLD_SETTINGS_EXT, OLD_THEME_FORMAT, settingKey } from '../legacy-names.js';
import { installAccountSecurity } from './account-security.js';
import { withOwnPassword } from './admin-password.js';
import { onManagementDom } from '../management-dom.js';
import { api, auth, ApiError, apiFetch, pageHeaders } from '../api.js';
import { state, ZOOM_PROFILES } from '../state.js';
import { HARDWARE_READ, whenAllowed } from '../route-access.js';
import { KibotoEventBus } from '../event-bus.js';
import { applyDesktopTheme, applyLcdTheme, setScreenLayoutStyle, hexToRgb, getContrastRatio } from './dashboard.js';
import { fitMiniPreviewScale, syncMiniPreviewTelemetry } from './mini-preview.js';
import { loadTexts, t } from '../i18n.js';
import { formatDateTime, formatFixed } from '../format.js';
import { escapeHtml, copyTextToClipboard } from '../utils.js';
import { showToast, showActionToast, showPromptToast, showConfirmToast, showDangerConfirm } from '../toast.js';
import { collections, collectionPicture, collectionFor } from './look-collections.js';
import {
  applyGlassSettings,
  applyWallpaperReadability,
  applyWallpaperChoice,
  storeChoice,
  readChoice,
} from './wallpapers.js';
import { applyDockSettings } from './dock.js';
import { initGlassTimePickers } from './time-picker.js';
import { setIconLabel } from '../ui/primitives.js';
import { DESKTOP_KEYS } from '../account-desktop-prefs.js';
import { fitAccent } from '../accent-fit.js';
import {
  DEFAULT_LOOK,
  THEMES,
  hasOwnLook,
  loadLook,
  lookColour,
  normalizeLook,
  saveLookToAccount,
  storeLook,
} from '../look.js';

await loadTexts('settingsm');

const $ = (id) => document.getElementById(id);

/**
 * Brightness and night dimming offered only where Kiboto can set the backlight: with the host's
 * /sys read-only every change failed and the controls did nothing (#71).
 * @param {boolean} possible
 * @param {Document} [doc]
 */
export function brightnessPossible(possible, doc = document) {
  for (const id of ['screen-bri-slider', 'screen-night-toggle', 'screen-night-bri']) {
    const el = /** @type {HTMLInputElement | null} */ (doc.getElementById(id));
    if (el) el.disabled = !possible;
  }
  const slider = doc.getElementById('screen-bri-slider');
  const row = slider?.parentElement;
  let note = doc.getElementById('screen-bri-unavailable');
  if (!possible && row && !note) {
    note = doc.createElement('div');
    note.id = 'screen-bri-unavailable';
    note.className = 'card-instruction';
    note.textContent = t(
      'settings.backlight_unavailable',
      "This screen's brightness can't be changed from Kiboto here."
    );
    row.after(note);
  } else if (possible && note) {
    note.remove();
  }
}

/** What the copy settings say under the existing-file rule: nothing, unless Overwrite is chosen. */
export function overwriteWarning(cfg) {
  const c = cfg || {};
  if (c.on_collision !== 'overwrite') return '';
  if (c.auto_ingest && !c.require_confirmation) {
    return t(
      'copy.overwrite_warn_auto',
      'Copying starts by itself when a card goes in, and files with the same name already in the folder are replaced without asking.'
    );
  }
  return t('copy.overwrite_warn', "Files with the same name already in the folder are replaced by the card's copy.");
}

/**
 * Renders calm jump cards into Settings -> Hardware front-panel slots (retiring fragile
 * DOM reparenting between Settings and Front Panel) while keeping Fans in Settings.
 */
export function restoreHardwareTabsToManagement() {
  const drawer = $('led-drawer') || document.querySelector('.slide-drawer');
  if (drawer && drawer.classList.contains('open')) {
    return;
  }

  const fansSlot = $('mgmt-pane-hardware-fans-slot');
  const tabFans = $('tab-fans');
  if (fansSlot && tabFans && tabFans.parentElement !== fansSlot) {
    fansSlot.appendChild(tabFans);
  }

  const jumpSlots = [
    ['mgmt-pane-hardware-lcd-slot', 'screen', t('hw.sec_screen', 'Front screen')],
    ['mgmt-pane-hardware-led-slot', 'light', t('front.light', 'Front light')],
    ['mgmt-pane-hardware-copy-slot', 'copy', t('hwo.tab_copy', 'Copy button')],
  ];
  for (const [slotId, tabName, label] of jumpSlots) {
    const slot = $(slotId);
    if (!slot || slot.querySelector('[data-front-jump-card]')) continue;
    const card = document.createElement('div');
    card.className = 'hwo-jump-card';
    card.dataset.frontJumpCard = tabName;
    const copy = document.createElement('div');
    copy.className = 'hwo-jump-copy';
    const title = document.createElement('strong');
    title.className = 'hwo-jump-title';
    title.textContent = label;
    const desc = document.createElement('span');
    desc.className = 'hwo-jump-summary';
    desc.textContent = t('fscr.moved', 'The screen, the front light and the copy button are set in Front Panel.');
    copy.append(title, desc);
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-pill-toggle is-small is-primary';
    btn.textContent = t('hwo.jump_front', 'Open Front Panel ›');
    btn.addEventListener('click', () => {
      import('./front-screen-app.js').then((m) => m.openFrontScreenApp({ tab: tabName })).catch(() => {});
    });
    card.append(copy, btn);
    slot.replaceChildren(card);
  }
}
window.restoreHardwareTabsToManagement = restoreHardwareTabsToManagement;

export function mountTabsInDrawer(requestedTabId = null) {
  const safeTabId = typeof requestedTabId === 'string' && requestedTabId.trim() ? requestedTabId.trim() : null;
  const drawerContainer = $('drawer-tabs-container') || $('led-drawer') || document.querySelector('.slide-drawer');
  if (!drawerContainer) return;

  const tabLayout = $('tab-layout');
  const tabLed = $('tab-led');
  const tabFans = $('tab-fans');
  const tabButtons = $('tab-buttons');

  if (tabLayout && tabLayout.parentElement !== drawerContainer) {
    drawerContainer.appendChild(tabLayout);
  }
  if (tabLed && tabLed.parentElement !== drawerContainer) {
    drawerContainer.appendChild(tabLed);
  }
  if (tabFans && tabFans.parentElement !== drawerContainer) {
    drawerContainer.appendChild(tabFans);
  }
  if (tabButtons && tabButtons.parentElement !== drawerContainer) {
    drawerContainer.appendChild(tabButtons);
  }

  const activeBtn = document.querySelector('.drawer-tab-btn.active');
  const activeTabId = safeTabId || (activeBtn ? activeBtn.dataset.tab : 'tab-layout');
  [tabLayout, tabLed, tabFans, tabButtons].forEach((t) => {
    if (t) {
      if (t.id === activeTabId) {
        t.classList.add('active');
      } else {
        t.classList.remove('active');
      }
    }
  });
}
window.mountTabsInDrawer = mountTabsInDrawer;

/**
 * Opens the Hardware page where a drawer tab used to open (Hardware 2, decision 5a): the slide-out
 * drawer is no longer shown. The name stays for the links, keys and notifications that call it.
 */
export function openDrawer(tabId = null) {
  const target = typeof tabId === 'string' && tabId.trim() ? tabId.trim() : 'tab-fans';
  if (typeof window.openManagementWindow !== 'function') return;
  const pane = {
    'tab-fans': 'mgmt-pane-hardware-fans',
    'tab-led': 'mgmt-pane-hardware-led',
    'tab-layout': 'mgmt-pane-hardware-lcd', // what the front screen shows
    'tab-buttons': 'mgmt-pane-copy',
  };
  window.openManagementWindow(pane[target] || 'mgmt-sec-hardware');
}
window.openDrawer = openDrawer;

export function closeDrawer() {
  const drawer = $('led-drawer') || document.querySelector('.slide-drawer');
  const overlay = $('drawer-overlay') || document.querySelector('.drawer-backdrop');
  if (drawer && overlay) {
    drawer.classList.remove('open');
    overlay.classList.remove('open');
    document.body.classList.remove('drawer-is-open');
    restoreHardwareTabsToManagement();
    setTimeout(() => {
      fitMiniPreviewScale();
      syncMiniPreviewTelemetry();
    }, 50);
  }
}
window.closeDrawer = closeDrawer;

/** The clock card's one line: which zone and which clock the screen uses (UX-25). */
export function renderClockSummary(changed) {
  const el = $('clock-summary');
  if (!el) return;
  // the person's own clock (an event carries it); before one, this browser's zone
  const zone = (changed && changed.zone) || Intl.DateTimeFormat().resolvedOptions().timeZone;
  const format = (changed && changed.format) || state.clockFormat;
  el.textContent = t('settings.clock_summary', '{zone} · {format}', {
    zone: zone || t('tz.local', 'Local time'),
    format: format === '12' ? t('tz.h12', '12-hour') : t('tz.h24', '24-hour'),
  });
}

let _initDone = false;
/**
 * initSettings once per page. The desktop runs it while idle (main.js); a phone never does, so the
 * Front panel and Hardware panel run it when they show the front light or the copy button (frontcv-c).
 * @returns {boolean} true the first time
 */
export function initSettingsOnce() {
  if (_initDone) return false;
  _initDone = true;
  initSettings();
  return true;
}
/** Tests only: lets initSettingsOnce run again. */
export function _resetSettingsInitForTesting() {
  _initDone = false;
}

export function initSettings() {
  if (
    state.isLcdDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=lcd')) ||
    (document.body && document.body.classList.contains('lcd-direct'))
  ) {
    return;
  }

  const toggleBtn = $('drawer-toggle-btn');
  const suiteBtn = $('suite-toolkit-btn') || $('toolkit-suite-btn');
  const closeBtn = $('drawer-close-btn');
  const overlay = $('drawer-overlay') || document.querySelector('.drawer-backdrop');

  // --- Drawer Tabs Switching ---
  const dynamicTitle = $('drawer-dynamic-title');
  const dynamicDesc = $('drawer-dynamic-desc');
  const tabBtns = document.querySelectorAll('.drawer-tab-btn');

  function updateDrawerDynamicHeader(targetId) {
    if (!targetId) {
      const activeBtn = document.querySelector('.drawer-tab-btn.active');
      targetId = activeBtn ? activeBtn.dataset.tab : 'tab-layout';
    }
    if (targetId === 'tab-layout') {
      if (dynamicTitle) dynamicTitle.textContent = t('settings.tab_layout_title', 'Dashboard layout');
      if (dynamicDesc)
        dynamicDesc.textContent = t(
          'settings.tab_layout_desc',
          'Configure dashboard sizes, visibility, and layout presets.'
        );
    } else if (targetId === 'tab-led') {
      if (dynamicTitle) dynamicTitle.textContent = t('settings.tab_led_title', 'LED Strip bar');
      if (dynamicDesc)
        dynamicDesc.textContent = t('settings.tab_led_desc', 'Adjust physical lighting and reactive hardware alerts.');
    } else if (targetId === 'tab-fans') {
      if (dynamicTitle) dynamicTitle.textContent = t('settings.tab_fans_title', 'Fans');
      if (dynamicDesc)
        dynamicDesc.textContent = t(
          'settings.tab_fans_desc',
          'Configure cooling thresholds and dynamic thermal curves.'
        );
    } else if (targetId === 'tab-buttons') {
      if (dynamicTitle) dynamicTitle.textContent = t('settings.tab_buttons_title', 'Copy button');
      if (dynamicDesc)
        dynamicDesc.textContent = t(
          'settings.tab_buttons_desc',
          'What the copy button on the front does with a memory card.'
        );
    }
  }

  tabBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.drawer-tab-btn').forEach((b) => b.classList.remove('active'));
      document.querySelectorAll('.drawer-tab-content').forEach((c) => c.classList.remove('active'));
      btn.classList.add('active');
      const targetId = btn.dataset.tab;
      const targetContent = $(targetId);
      if (targetContent) targetContent.classList.add('active');
      updateDrawerDynamicHeader(targetId);
    });
  });

  if (toggleBtn) toggleBtn.addEventListener('click', () => openDrawer());
  if (suiteBtn) suiteBtn.addEventListener('click', () => openDrawer());
  if (closeBtn) closeBtn.addEventListener('click', closeDrawer);
  if (overlay) overlay.addEventListener('click', closeDrawer);

  let wheelZoomCooldown = 0;
  window.addEventListener(
    'wheel',
    (e) => {
      if (
        /** @type {HTMLElement} */ (e.target).closest('.slide-drawer') ||
        /** @type {HTMLElement} */ (e.target).closest('.smart-modal-window, #console-window') ||
        /** @type {HTMLElement} */ (e.target).closest('#mini-lcd-canvas') ||
        /** @type {HTMLElement} */ (e.target).closest(
          '.file-manager-window, .os-window, .cmd-palette-modal, .mgmt-detail-card'
        )
      ) {
        return;
      }
      const now = Date.now();
      if (now - wheelZoomCooldown < 150) return;

      if (e.deltaY < 0 && state.currentZoomIdx < ZOOM_PROFILES.length - 1) {
        state.setZoomIdx(state.currentZoomIdx + 1);
        wheelZoomCooldown = now;
      } else if (e.deltaY > 0 && state.currentZoomIdx > 0) {
        state.setZoomIdx(state.currentZoomIdx - 1);
        wheelZoomCooldown = now;
      }
    },
    { passive: true }
  );

  // --- Theme & Color Scheme Controls ---
  initThemeControls();
  initLcdStyleControls();

  // --- Clock: shown here, changed in one place, Settings → Time & language (UX-25) ---
  renderClockSummary();
  KibotoEventBus.on?.('clock:changed', renderClockSummary);
  $('btn-clock-open-settings')?.addEventListener('click', () => {
    if (typeof window.openTimezoneModal === 'function') window.openTimezoneModal();
    else window.openManagementWindow?.('timezone');
  });

  // --- Universal Drawer Card Reordering & Locking ---
  const _cardReorderUpdaters = [];

  function setupCardContainerReordering({
    containerId,
    lockBtnId,
    storageOrderKey,
    storageLockKey,
    idAttr,
    ignoredSelectors = [],
  }) {
    const container = $(containerId);
    const lockBtn = $(lockBtnId);
    if (!container) return;

    let isLocked = localStorage.getItem(storageLockKey) !== 'false';

    function setLockState(locked) {
      isLocked = locked;
      localStorage.setItem(storageLockKey, String(isLocked));
      container.classList.toggle('locked', isLocked);
      if (lockBtn) {
        setIconLabel(
          lockBtn,
          isLocked ? '🔒' : '🔓',
          isLocked ? t('settings.btn_locked', 'Locked') : t('settings.btn_reorder', 'Reorder')
        );
        lockBtn.classList.toggle('unlocked', !isLocked);
      }
      container.querySelectorAll('.draggable-card').forEach((card) => {
        card.setAttribute('draggable', String(!isLocked));
      });
    }

    _cardReorderUpdaters.push(() => {
      if (lockBtn) {
        setIconLabel(
          lockBtn,
          isLocked ? '🔒' : '🔓',
          isLocked ? t('settings.btn_locked', 'Locked') : t('settings.btn_reorder', 'Reorder')
        );
      }
    });

    const savedOrder = JSON.parse(localStorage.getItem(storageOrderKey) || '[]');
    if (savedOrder.length > 0) {
      const cardMap = {};
      container.querySelectorAll('.draggable-card').forEach((c) => {
        const id = c.dataset[idAttr];
        if (id) cardMap[id] = c;
      });
      savedOrder.forEach((id) => {
        if (cardMap[id]) container.appendChild(cardMap[id]);
      });
    }

    let draggedCard = null;
    let allowDrag = false;

    container.addEventListener('mousedown', (e) => {
      for (const sel of ignoredSelectors) {
        if (/** @type {HTMLElement} */ (e.target).closest(sel)) {
          allowDrag = false;
          return;
        }
      }
      allowDrag = !isLocked && !!(/** @type {HTMLElement} */ (e.target).closest('.drag-handle'));
    });

    container.querySelectorAll('.draggable-card').forEach((card) => {
      card.addEventListener('dragstart', (e) => {
        if (isLocked || !allowDrag) {
          e.preventDefault();
          return false;
        }
        draggedCard = card;
        card.classList.add('dragging');
        e.dataTransfer.effectAllowed = 'move';
        const cardId = card.dataset[idAttr] || '';
        e.dataTransfer.setData('text/plain', cardId);
      });

      card.addEventListener('dragend', () => {
        allowDrag = false;
        if (draggedCard) draggedCard.classList.remove('dragging');
        container.querySelectorAll('.draggable-card').forEach((c) => c.classList.remove('drag-over'));
        const order = Array.from(container.querySelectorAll('.draggable-card'))
          .map((c) => c.dataset[idAttr])
          .filter(Boolean);
        localStorage.setItem(storageOrderKey, JSON.stringify(order));
      });

      card.addEventListener('dragover', (e) => {
        if (isLocked || !draggedCard) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        const targetCard = /** @type {HTMLElement} */ (e.target).closest('.draggable-card');
        if (targetCard && targetCard !== draggedCard && targetCard.parentElement === container) {
          const rect = targetCard.getBoundingClientRect();
          const next = (e.clientY - rect.top) / (rect.bottom - rect.top) > 0.5;
          container.insertBefore(draggedCard, (next && targetCard.nextSibling) || targetCard);
        }
      });
    });

    if (lockBtn) lockBtn.addEventListener('click', () => setLockState(!isLocked));
    setLockState(isLocked);
  }

  // 1. Dashboard Layout Cards
  setupCardContainerReordering({
    containerId: 'layout-sections-container',
    lockBtnId: 'layout-cards-lock-btn',
    storageOrderKey: 'lcd_dash_card_order',
    storageLockKey: 'lcd_dash_cards_locked',
    idAttr: 'layoutCardId',
    ignoredSelectors: ['#mini-lcd-canvas', '.dash-reorder-flow'],
  });

  // 2. LED Strip Bar Cards
  setupCardContainerReordering({
    containerId: 'drawer-cards-container',
    lockBtnId: 'drawer-lock-btn',
    storageOrderKey: 'lcd_led_card_order',
    storageLockKey: 'lcd_led_cards_locked',
    idAttr: 'cardId',
  });

  // 3. Fans: no longer rearranged (Hardware 2): fan status, fan stop and the modes first, the rest in
  // the Advanced fold. The curve is drawn again when the fold opens (it had no width while closed).
  document.getElementById('fan-advanced')?.addEventListener('toggle', () => window.dispatchEvent(new Event('resize')));

  // 4. Copy button: no longer rearranged (frontcv-c): the card slot, then its settings

  // --- Screen Backlight & Night Dimming ---
  // the front screen and copy button are read only for an account that may (kidview)
  whenAllowed(HARDWARE_READ, () =>
    api
      .get('/api/lcd_status')
      .then((st) => brightnessPossible(st?.brightness_possible !== false))
      .catch(() => {})
  );
  const screenBriSlider = /** @type {HTMLInputElement} */ ($('screen-bri-slider'));
  const screenBriVal = $('screen-bri-val');
  const screenPowerBtn = $('btn-toggle-screen-power');
  const screenNightToggle = /** @type {HTMLInputElement} */ ($('screen-night-toggle'));
  const screenNightStart = /** @type {HTMLInputElement} */ ($('screen-night-start'));
  const screenNightEnd = /** @type {HTMLInputElement} */ ($('screen-night-end'));
  const screenNightBri = /** @type {HTMLInputElement} */ ($('screen-night-bri'));
  const screenCarouselSelect = /** @type {HTMLSelectElement} */ ($('screen-carousel-select'));
  let screenDebounce = null;
  let screenPower = true;
  let lastNonZeroBrightness = 100;

  function updateScreenPowerUI() {
    const bri = parseInt(screenBriSlider ? screenBriSlider.value : '100', 10);
    if (bri > 0) {
      lastNonZeroBrightness = bri;
    }
    const isOff = !screenPower || bri <= 0;
    if (screenBriVal) {
      screenBriVal.textContent = isOff ? 'OFF' : `${bri}%`;
      screenBriVal.style.color = isOff ? 'var(--muted)' : '';
    }
    if (screenPowerBtn) {
      screenPowerBtn.textContent = isOff
        ? t('settings.screen_turn_on', 'Turn On')
        : t('settings.screen_turn_off', 'Turn Off');
      screenPowerBtn.style.borderColor = isOff ? 'rgba(51, 205, 184, 0.5)' : '';
      screenPowerBtn.style.color = isOff ? 'var(--ok2, #33cdb8)' : '';
    }
    if (screenBriSlider) {
      screenBriSlider.style.opacity = isOff ? '0.45' : '1';
    }
    const badge = $('lcd-renderer-badge');
    if (badge && !['missing', 'disabled'].includes(badge.dataset.lcdState)) {
      if (isOff) {
        badge.textContent = t('stg.lcd_badge_off', 'LCD: SCREEN OFF');
        badge.className = 'lcd-status-badge lcd-status-disabled';
        badge.title = t('ui.physical_lcd_display_is_turned', 'Physical LCD display is turned off (0 FPS).');
        badge.setAttribute('data-i18n-title', 'ui.physical_lcd_display_is_turned');
      } else {
        badge.textContent = t('stg.lcd_badge_on', 'Screen on');
        badge.className = 'lcd-status-badge lcd-status-active';
        badge.title = t('ui.lcd_direct_output_is_actively', 'LCD direct output is actively streaming.');
        badge.setAttribute('data-i18n-title', 'ui.lcd_direct_output_is_actively');
      }
    }
  }

  async function postScreenState() {
    const bri = parseInt(screenBriSlider ? screenBriSlider.value : '100', 10);
    const payload = {
      power: screenPower && bri > 0,
      brightness: bri,
      night_mode: screenNightToggle ? screenNightToggle.checked : false,
      night_start: screenNightStart ? screenNightStart.value : '23:00',
      night_end: screenNightEnd ? screenNightEnd.value : '07:00',
      night_brightness: parseInt(screenNightBri ? screenNightBri.value : '10', 10),
    };
    try {
      await api.post('/api/screen', payload);
    } catch (e) {
      console.warn('Failed to update screen state', e);
    }
  }

  async function fetchScreenState() {
    try {
      const data = await api.get('/api/screen');
      if (data.power !== undefined) {
        screenPower = data.power !== false && data.power !== 'off';
      }
      if (screenBriSlider && data.brightness !== undefined) {
        screenBriSlider.value = data.brightness;
        if (data.brightness > 0) lastNonZeroBrightness = data.brightness;
      }
      if (screenNightToggle) screenNightToggle.checked = Boolean(data.night_mode);
      if (screenNightStart && data.night_start) screenNightStart.value = data.night_start;
      if (screenNightEnd && data.night_end) screenNightEnd.value = data.night_end;
      initGlassTimePickers($('tab-layout') || document);
      if (screenNightBri && data.night_brightness !== undefined) screenNightBri.value = data.night_brightness;
      updateScreenPowerUI();
    } catch (e) {
      console.warn('Failed to fetch screen state', e);
    }

    try {
      const lcdData = await api.get('/api/lcd/page');
      if (screenCarouselSelect && lcdData.cycle_seconds !== undefined) {
        screenCarouselSelect.value = String(lcdData.cycle_seconds);
      }
    } catch (e) {
      console.warn('Failed to fetch LCD carousel state', e);
    }
  }

  whenAllowed(HARDWARE_READ, fetchScreenState);

  if (screenPowerBtn) {
    screenPowerBtn.addEventListener('click', async () => {
      const bri = parseInt(screenBriSlider ? screenBriSlider.value : '100', 10);
      const currentlyOff = !screenPower || bri <= 0;
      if (currentlyOff) {
        screenPower = true;
        if (screenBriSlider && bri <= 0) {
          screenBriSlider.value = String(lastNonZeroBrightness || 100);
        }
      } else {
        screenPower = false;
      }
      updateScreenPowerUI();
      await postScreenState();
      showToast(screenPower ? 'Physical LCD screen turned on' : 'Physical LCD screen turned off', 'info');
    });
  }

  if (screenCarouselSelect) {
    screenCarouselSelect.addEventListener('change', async (e) => {
      const secs = parseInt(/** @type {HTMLInputElement} */ (e.target).value, 10);
      try {
        await api.post('/api/lcd/page', { cycle_seconds: secs });
        showToast(secs > 0 ? `Auto-cycling LCD every ${secs}s` : 'Auto-cycling disabled (manual control)', 'info');
      } catch (err) {
        showToast(t('toast.failed_to_update_lcd_cycle_rate', 'Failed to update LCD cycle rate'), 'error');
      }
    });
  }

  if (screenBriSlider) {
    screenBriSlider.addEventListener('input', (e) => {
      const val = parseInt(/** @type {HTMLInputElement} */ (e.target).value, 10);
      screenPower = val > 0;
      updateScreenPowerUI();
      clearTimeout(screenDebounce);
      screenDebounce = setTimeout(postScreenState, 100);
    });
    screenBriSlider.addEventListener('change', (e) => {
      const val = parseInt(/** @type {HTMLInputElement} */ (e.target).value, 10);
      screenPower = val > 0;
      updateScreenPowerUI();
      clearTimeout(screenDebounce);
      postScreenState();
    });
  }
  if (screenNightToggle) screenNightToggle.addEventListener('change', postScreenState);
  if (screenNightStart) screenNightStart.addEventListener('change', postScreenState);
  if (screenNightEnd) screenNightEnd.addEventListener('change', postScreenState);
  if (screenNightBri) screenNightBri.addEventListener('change', postScreenState);

  // --- Hardware Auto-Copy Button Config ---
  const btnCopyToggle = /** @type {HTMLInputElement} */ ($('btn-copy-toggle'));
  const btnCopyOptions = $('btn-copy-options');
  const btnCopySrc = /** @type {HTMLSelectElement} */ ($('btn-copy-src'));
  const btnCopyDst = /** @type {HTMLInputElement} */ ($('btn-copy-dst'));
  const btnCopyExif = /** @type {HTMLInputElement} */ ($('btn-copy-exif'));
  const btnCopyAutoIngest = /** @type {HTMLInputElement} */ ($('btn-copy-auto-ingest'));
  const btnCopyRequireConfirm = /** @type {HTMLInputElement} */ ($('btn-copy-require-confirm'));
  const btnCopyCollision = /** @type {HTMLSelectElement} */ ($('btn-copy-collision'));
  const btnCopyWarn = $('btn-copy-overwrite-warn');

  // Overwrite replaces files without a word unless the page says so (hardware report, finding 18)
  const showOverwriteWarning = () => {
    if (!btnCopyWarn) return;
    const rule = /** @type {HTMLSelectElement|null} */ (btnCopyCollision);
    const auto = /** @type {HTMLInputElement|null} */ (btnCopyAutoIngest);
    const ask = /** @type {HTMLInputElement|null} */ (btnCopyRequireConfirm);
    const text = overwriteWarning({
      on_collision: rule && rule.value,
      auto_ingest: !!(auto && auto.checked),
      require_confirmation: !ask || ask.checked,
    });
    btnCopyWarn.textContent = text;
    btnCopyWarn.hidden = !text;
  };

  // Card copy off: its settings stay visible but inactive. `inert` takes them out of
  // the tab order and the accessibility tree (an inactive control has no contrast
  // requirement), so the dimming no longer reads as low-contrast text.
  // The card slot's row (Scan, Copy now, Eject) sits in its own card since frontcv-c: both go together.
  function setCopyOptionsActive(on) {
    if (!btnCopyOptions) return;
    const parts = new Set([btnCopyOptions, ...document.querySelectorAll('[data-copy-options]')]);
    for (const part of parts) {
      const el = /** @type {HTMLElement} */ (part);
      el.toggleAttribute('inert', !on);
      el.style.opacity = on ? '1' : '0.45';
      el.style.transition = 'opacity 0.2s ease';
    }
  }

  async function loadButtonConfig() {
    try {
      const data = await api.get('/api/buttons');
      if (btnCopyToggle) btnCopyToggle.checked = !!data.enabled;
      if (btnCopySrc) btnCopySrc.value = data.source || 'sd';
      if (btnCopyDst) btnCopyDst.value = data.dest || '';
      if (btnCopyExif) btnCopyExif.checked = data.use_exif !== false;
      if (btnCopyAutoIngest) btnCopyAutoIngest.checked = !!data.auto_ingest;
      if (btnCopyRequireConfirm) btnCopyRequireConfirm.checked = data.require_confirmation !== false;
      if (btnCopyCollision) btnCopyCollision.value = data.on_collision || 'skip';
      showOverwriteWarning();

      setCopyOptionsActive(!!data.enabled);
      const statusText = $('btn-copy-status-text');
      if (statusText) {
        statusText.textContent = data.enabled ? t('stg.copy_on', 'On') : t('stg.copy_off', 'Off');
        statusText.style.color = data.enabled ? 'var(--role-success-text, #2ecc71)' : 'inherit';
      }
    } catch (e) {
      console.warn('Failed to load button config', e);
    }
  }

  async function saveButtonConfig(e) {
    try {
      await api.post('/api/buttons', {
        enabled: btnCopyToggle ? btnCopyToggle.checked : false,
        action: 'copy',
        source: btnCopySrc ? btnCopySrc.value : 'sd',
        dest: (btnCopyDst && btnCopyDst.value.trim()) || undefined,
        use_exif: btnCopyExif ? btnCopyExif.checked : true,
        auto_ingest: btnCopyAutoIngest ? btnCopyAutoIngest.checked : false,
        require_confirmation: btnCopyRequireConfirm ? btnCopyRequireConfirm.checked : true,
        on_collision: btnCopyCollision ? btnCopyCollision.value : 'skip',
      });
      showToast(t('toast.button_configuration_saved', 'Button configuration saved'), 'success');
    } catch (err) {
      showToast(t('toast.config_error', 'Config error: {error}', { error: err.message }), 'error');
      loadButtonConfig();
    }
  }

  if (btnCopyToggle) {
    btnCopyToggle.addEventListener('change', (e) => {
      const isEnabled = /** @type {HTMLInputElement} */ (e.target).checked;
      setCopyOptionsActive(isEnabled);
      const statusText = $('btn-copy-status-text');
      if (statusText) {
        statusText.textContent = isEnabled ? t('stg.copy_on', 'On') : t('stg.copy_off', 'Off');
        statusText.style.color = isEnabled ? 'var(--role-success-text, #2ecc71)' : 'inherit';
      }
      saveButtonConfig();
    });
  }

  // every setting saves when it changes; there is no Save button to forget
  if (btnCopySrc) btnCopySrc.addEventListener('change', () => saveButtonConfig());
  for (const el of [btnCopyAutoIngest, btnCopyRequireConfirm, btnCopyCollision]) {
    if (el) {
      el.addEventListener('change', () => {
        showOverwriteWarning();
        saveButtonConfig();
      });
    }
  }
  window.addEventListener('kiboto:lang-changed', showOverwriteWarning);
  if (btnCopyExif) btnCopyExif.addEventListener('change', () => saveButtonConfig());
  if (btnCopyDst) {
    btnCopyDst.addEventListener('change', saveButtonConfig);
  }

  const btnMediaRescan = $('btn-media-rescan');
  if (btnMediaRescan) {
    btnMediaRescan.addEventListener('click', async () => {
      btnMediaRescan.textContent = t('ui.scanning', 'Scanning…');
      try {
        await api.post('/api/copy/rescan');
        KibotoEventBus.emit('media:slots_rescanned');
        showToast(t('media.scan_complete', 'Media slots rescanned.'), 'info');
      } catch (err) {
        showToast(t('toast.scan_failed', 'Scan failed: {error}', { error: err.message || err }), 'error');
      } finally {
        setTimeout(() => {
          setIconLabel(btnMediaRescan, '🔄', t('ui.scan', 'Scan'));
        }, 1000);
      }
    });
  }

  const btnMediaCopyNow = /** @type {HTMLButtonElement} */ ($('btn-media-copy-now'));
  if (btnMediaCopyNow) {
    btnMediaCopyNow.addEventListener('click', async () => {
      const srcSlot = btnCopySrc ? btnCopySrc.value : 'sd';
      const dstPath = btnCopyDst ? btnCopyDst.value : '/mnt/user/';
      btnMediaCopyNow.disabled = true;
      const origText = btnMediaCopyNow.textContent;
      btnMediaCopyNow.textContent = t('ui.starting', 'Starting…');
      try {
        await api.post('/api/copy/start', {
          source: srcSlot,
          dest: dstPath,
          use_exif: btnCopyExif ? btnCopyExif.checked : true,
        });
        showToast(t('media.copy_started', 'Starting ingest from media slot…'), 'success');
      } catch (err) {
        showToast(t('toast.copy_failed', 'Copy failed: {error}', { error: err.message || err }), 'error');
      } finally {
        setTimeout(() => {
          if (btnMediaCopyNow) {
            btnMediaCopyNow.disabled = false;
            btnMediaCopyNow.textContent = origText;
          }
        }, 1500);
      }
    });
  }

  const btnMediaEject = $('btn-media-eject');
  if (btnMediaEject) {
    btnMediaEject.addEventListener('click', async () => {
      const srcSlot = btnCopySrc ? btnCopySrc.value : 'sd';
      try {
        await api.post('/api/copy/eject', { slot: srcSlot });
        KibotoEventBus.emit('media:slot_ejected', srcSlot);
        showToast(t('media.ejected', 'Card safely unmounted and ejected. You can now remove it.'), 'info');
      } catch (err) {
        showToast(t('toast.eject_failed', 'Eject failed: {error}', { error: err.message || err }), 'error');
      }
    });
  }

  whenAllowed(HARDWARE_READ, loadButtonConfig);

  // --- Folder Selection Integration ---
  KibotoEventBus.on('folder_selected', (path) => {
    if (btnCopyDst) {
      btnCopyDst.value = path;
      saveButtonConfig();
    }
  });

  // My account's password form and Sign out, Security's "turn off admin": also wired by those pages
  // themselves, so they work where this drawer code never loads (phones, NPERF-5)
  onManagementDom(() => installAccountSecurity());

  // --- Card Minimize / Collapse Toggle ---
  document.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement} */ (e.target).closest('.btn-minimize');
    if (!btn) return;
    const card = btn.closest('.draggable-card');
    if (!card) return;
    card.classList.toggle('card-collapsed');

    const collapsed = [];
    document.querySelectorAll('.draggable-card.card-collapsed').forEach((c) => {
      const id =
        c.dataset.layoutCardId ||
        c.dataset.ledCardId ||
        c.dataset.fanCardId ||
        c.dataset.btnCardId ||
        c.dataset.miscCardId;
      if (id) collapsed.push(id);
    });
    localStorage.setItem('kiboto_collapsed_cards', JSON.stringify(collapsed));
  });

  try {
    const collapsed = JSON.parse(localStorage.getItem('kiboto_collapsed_cards') || '[]');
    document.querySelectorAll('.draggable-card').forEach((c) => {
      const id =
        c.dataset.layoutCardId ||
        c.dataset.ledCardId ||
        c.dataset.fanCardId ||
        c.dataset.btnCardId ||
        c.dataset.miscCardId;
      if (id && collapsed.includes(id)) {
        c.classList.add('card-collapsed');
      }
    });
  } catch (e) {}

  // --- Global Keyboard Shortcuts ---
  window.addEventListener('keydown', (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const activeTag = document.activeElement ? document.activeElement.tagName.toLowerCase() : '';
    const consoleWin = document.getElementById('vm-console-window');
    const isConsoleActive =
      consoleWin &&
      !consoleWin.classList.contains('window-minimized') &&
      consoleWin.style.display !== 'none' &&
      (consoleWin.dataset.focused === 'true' || consoleWin.contains(document.activeElement));
    if (
      activeTag === 'input' ||
      activeTag === 'select' ||
      activeTag === 'textarea' ||
      /** @type {HTMLElement} */ (document.activeElement)?.isContentEditable ||
      isConsoleActive
    ) {
      if (e.key === 'Escape' && activeTag !== 'canvas') /** @type {HTMLElement} */ (document.activeElement)?.blur?.();
      return;
    }

    // No letter keys here: the old T/D drawer key fired inside Remote desktop and on any focused tile (OS10-UI-3).
    if (e.key === 'Escape') {
      KibotoEventBus.emit('modal:smart:close');
      closeDrawer();
    }
  });

  window.addEventListener('kiboto:lang-changed', () => {
    updateDrawerDynamicHeader();
    _cardReorderUpdaters.forEach((fn) => fn());
    syncThemeSettingsUI();
  });

  onManagementDom(restoreHardwareTabsToManagement);
}

let saveLcdDebounce = null;
export async function saveLcdThemeToServer(theme, customAccent, textClarity) {
  clearTimeout(saveLcdDebounce);
  saveLcdDebounce = setTimeout(async () => {
    try {
      await api.post('/api/system/client-preferences', {
        lcd_theme: theme,
        lcd_custom_accent: customAccent || '',
        lcd_text_clarity: textClarity ? 'true' : 'false',
      });
    } catch (e) {
      console.warn('[LCD THEME] Failed syncing LCD theme to server:', e);
    }
  }, 150);
}

/** Saves the desktop's look on the person's account (APP-B: a look belongs to the person; the
 *  household's desktop_theme stays the default for people who have no look yet). */
export function saveDesktopThemeToServer(_theme, _customAccent) {
  return saveLookToAccount(loadLook());
}

const THEME_NAMES = {
  lagoon: 'Lagoon',
  fjord: 'Fjord',
  moss: 'Moss',
  heather: 'Heather',
  canyon: 'Canyon',
  coral: 'Coral',
  dune: 'Dune',
  indigo: 'Indigo',
  slate: 'Slate',
  ...Object.fromEntries(collections.map(({ id, name }) => [id, name])),
};
const MODE_NAMES = { dark: 'Dark', light: 'Light', auto: 'Auto', sun: 'By sunset' };

/** "Dark · Fjord": what the Appearance pane says the look is. */
export function lookCaption(look) {
  const l = normalizeLook(look);
  return t('look.caption', '{mode} · {theme}', {
    mode: t('look.mode_' + l.mode, MODE_NAMES[l.mode]),
    theme: t('look.theme_' + l.theme, THEME_NAMES[l.theme]),
  });
}

/** Changes part of the look, puts it on the page and saves it on the person's account. */
export function updateLook(patch) {
  const look = normalizeLook({ ...loadLook(), ...patch });
  storeLook(look);
  applyDesktopTheme(look.theme, look.accent);
  saveLookToAccount(look, patch.theme ? 0 : 400);
  syncDesktopThemeUI();
  return look;
}

// --- Desktop Theme Workstation (Mission Control -> Appearance) ---
export function syncDesktopThemeUI() {
  const stored = loadLook();
  const look = normalizeLook({
    ...stored,
    theme: THEMES.includes(state.desktopTheme) ? state.desktopTheme : stored.theme,
    accent: typeof state.desktopCustomAccent === 'string' ? state.desktopCustomAccent : stored.accent,
  });
  const curTheme = look.theme;
  const curAccent = look.accent;

  document.querySelectorAll('[data-look-mode]').forEach((btn) => {
    const on = btn.getAttribute('data-look-mode') === look.mode;
    btn.classList.toggle('active', on);
    btn.setAttribute('aria-checked', on ? 'true' : 'false');
  });
  const trueBlack = /** @type {HTMLInputElement | null} */ ($('look-true-black'));
  if (trueBlack) {
    trueBlack.checked = look.trueBlack;
    trueBlack.disabled = look.mode === 'light'; // True black is a dark-mode option
  }
  const tint = /** @type {HTMLInputElement | null} */ ($('look-tint'));
  if (tint && document.activeElement !== tint) tint.value = String(Math.round(look.tint * 100));
  const follow = /** @type {HTMLInputElement | null} */ ($('look-wallpaper-accent'));
  if (follow) follow.checked = look.wallpaperAccent;

  document.querySelectorAll('.desktop-theme-preset').forEach((card) => {
    const isThis = card.dataset.themeId === curTheme;
    card.tabIndex = isThis ? 0 : -1;
    card.classList.toggle('active', isThis);
    card.setAttribute('aria-checked', isThis ? 'true' : 'false'); // a radio: aria-selected is not allowed
  });

  const badge = $('desktop-theme-active-badge');
  if (badge) {
    badge.textContent = lookCaption(look);
    badge.style.setProperty('--badge-colour', lookColour(look));
    badge.style.borderColor = lookColour(look);
  }

  const picker = /** @type {HTMLInputElement} */ ($('desktop-custom-color-picker'));
  const hexVal = $('desktop-custom-hex-val');
  if (picker && curAccent) {
    picker.value = curAccent;
  }
  // the colour as it is drawn in this mode: an own accent fitted to it (accent-fit.js, A11-UX-1)
  const dark = !document.body.classList.contains('theme-light');
  const currentAccentOrBrand = curAccent ? fitAccent(curAccent, dark) : lookColour(look, dark);
  if (hexVal) {
    hexVal.textContent = currentAccentOrBrand.toUpperCase();
  }

  // Live WCAG 2.2 AA Contrast Badge: the accent against the colours it is really drawn with
  const contrastBadge = $('desktop-contrast-badge');
  if (contrastBadge) {
    const ratio = accentContrast(currentAccentOrBrand, look);
    const level = ratio >= 7.0 ? 'aaa' : ratio >= 4.5 ? 'aa' : 'low';
    contrastBadge.textContent =
      level === 'aaa'
        ? t('stg.aaa', 'Very easy to read (AAA)')
        : level === 'aa'
          ? t('stg.aa', 'Easy to read (AA)')
          : t('stg.low', 'Hard to read ({ratio}:1)', { ratio: formatFixed(ratio, 1) });
    contrastBadge.className = `desktop-contrast-badge kb-tag ${level === 'low' ? 'kb-tag--crit' : 'kb-tag--ok'}`;
  }

  document.querySelectorAll('.desktop-color-chip').forEach((chip) => {
    chip.classList.toggle('active', chip.dataset.color && chip.dataset.color.toLowerCase() === curAccent.toLowerCase());
  });
  // the first dot is the theme's own colour (setcv-c, SettingsLook): chosen while no colour of your own is
  const own = $('desktop-theme-reset-accent-btn');
  own?.classList.toggle('active', !curAccent);
  own?.setAttribute('aria-pressed', curAccent ? 'false' : 'true');
}

/** A colour token as the page has it now (hex), or null when it is not a plain hex colour. */
function tokenRgb(/** @type {string} */ name) {
  const body = typeof document !== 'undefined' ? document.body : null;
  return body ? hexToRgb(getComputedStyle(body).getPropertyValue(name).trim()) : null;
}

/**
 * How readable the accent is where it is used (A11-UX-1, the badge): as words on this mode's cards
 * (--card: light or dark mode, true black) and as the fill behind its button words
 * (--accent-contrast-fg); the worse of the two. Before, it was measured against a fixed dark blue
 * that is no Kiboto surface, in light mode too, and said "Easy to read" for white on amber (2.1:1).
 * @param {string} accent #hex
 * @param {{trueBlack?: boolean}} look
 */
export function accentContrast(accent, look = {}) {
  const rgb = hexToRgb(accent);
  if (!rgb) return 4.5;
  const light = typeof document !== 'undefined' && document.body?.classList.contains('theme-light');
  const card = look.trueBlack && !light ? [0, 0, 0] : tokenRgb('--card') || (light ? [255, 255, 255] : [18, 27, 30]);
  const words = tokenRgb('--accent-contrast-fg');
  const onCard = getContrastRatio(rgb, card);
  return words ? Math.min(onCard, getContrastRatio(rgb, words)) : onCard;
}

export function renderExtractedChips(colors) {
  const container = $('wallpaper-extracted-chips');
  if (!container) return;
  container.innerHTML = '';
  colors.forEach((hex) => {
    const btn = document.createElement('button');
    btn.className = 'desktop-color-chip color-chip-btn';
    btn.dataset.color = hex;
    btn.style.background = hex;
    btn.title = t('stg.extracted', 'Extracted: {hex}', { hex: hex.toUpperCase() });
    if (state.desktopCustomAccent && state.desktopCustomAccent.toLowerCase() === hex.toLowerCase()) {
      btn.classList.add('active');
    }
    btn.addEventListener('click', () => {
      ownAccent();
      applyDesktopTheme(state.desktopTheme, hex);
      saveDesktopThemeToServer(state.desktopTheme, hex);
      syncDesktopThemeUI();
      container.querySelectorAll('.desktop-color-chip').forEach((c) => c.classList.remove('active'));
      btn.classList.add('active');
    });
    container.appendChild(btn);
  });
}

export async function sampleWallpaperPalette() {
  const container = $('wallpaper-extracted-chips');
  if (!container) return;
  const fallback = ['#33cdb8', '#38bdf8', '#3bf58b', '#ffbe40', '#c084fc', '#f43f5e'];
  container.innerHTML = `<span style="font-size:var(--kb-fs-xs); color:var(--lt-ink-brand, var(--brand)); display:flex; align-items:center; gap:6px;"><span class="spinner-inline" style="width:12px; height:12px; border-width:2px;"></span> ${t('stg.sampling', 'Sampling wallpaper pixels…')}</span>`;
  const accent = await import('./wallpaper-accent.js');
  const url = accent.currentWallpaperUrl();
  const found = url ? await accent.wallpaperColours(url) : [];
  if (!found.length) {
    renderExtractedChips(fallback);
    showToast(t('settings.palette_sampled_default', 'Sampled default theme accents'), 'info');
    return;
  }
  renderExtractedChips([...found, ...fallback.filter((f) => !found.includes(f))].slice(0, 6));
  showToast(t('settings.palette_extracted_success', 'Extracted 6 vibrant wallpaper accents!'), 'success');
}

/** A colour chosen by hand: the accent no longer follows the wallpaper (APP-D). */
function ownAccent() {
  const look = loadLook();
  if (look.wallpaperAccent) storeLook({ ...look, wallpaperAccent: false });
}

let _appearanceUndoSnapshot = null;
let _appearanceUndoTimer = null;
let appearanceSession = 0;
function forgetAppearanceUndo() {
  appearanceSession++;
  _appearanceUndoSnapshot = null;
  const keep = /** @type {HTMLInputElement|null} */ ($('look-keep-picture'));
  if (keep) keep.checked = false;
}
KibotoEventBus.on('auth:logout', forgetAppearanceUndo);
KibotoEventBus.on('desktop-prefs:owner-changed', forgetAppearanceUndo);

export function exportThemeBundle() {
  let savedBlur = 24,
    savedOpacity = 72,
    savedRadius = '12px',
    savedGlow = false;
  let savedDim = 15,
    savedBlurWp = 0;
  let savedDockPos = 'bottom',
    savedDockSize = 'medium',
    savedDockMag = true,
    savedDockScale = 1.45,
    savedDockAutoHide = false;
  let savedEco = false;

  try {
    if (localStorage.getItem('kiboto_glass_blur') !== null)
      savedBlur = parseInt(localStorage.getItem('kiboto_glass_blur'), 10);
    if (localStorage.getItem('kiboto_glass_opacity') !== null)
      savedOpacity = parseInt(localStorage.getItem('kiboto_glass_opacity'), 10);
    if (localStorage.getItem('kiboto_window_radius')) savedRadius = localStorage.getItem('kiboto_window_radius');
    if (localStorage.getItem('kiboto_window_glow') !== null)
      savedGlow = localStorage.getItem('kiboto_window_glow') === 'true';

    if (localStorage.getItem('kiboto_wallpaper_dim') !== null)
      savedDim = parseInt(localStorage.getItem('kiboto_wallpaper_dim'), 10);
    if (localStorage.getItem('kiboto_wallpaper_blur') !== null)
      savedBlurWp = parseInt(localStorage.getItem('kiboto_wallpaper_blur'), 10);

    if (localStorage.getItem('kiboto_dock_position')) savedDockPos = localStorage.getItem('kiboto_dock_position');
    if (localStorage.getItem('kiboto_dock_size')) savedDockSize = localStorage.getItem('kiboto_dock_size');
    if (localStorage.getItem('kiboto_dock_magnification') !== null)
      savedDockMag = localStorage.getItem('kiboto_dock_magnification') !== 'false';
    if (localStorage.getItem('kiboto_dock_scale') !== null)
      savedDockScale = parseFloat(localStorage.getItem('kiboto_dock_scale'));
    if (localStorage.getItem('kiboto_dock_autohide') !== null)
      savedDockAutoHide = localStorage.getItem('kiboto_dock_autohide') === 'true';

    if (localStorage.getItem('kiboto_eco_mode') !== null) savedEco = localStorage.getItem('kiboto_eco_mode') === 'true';
  } catch (e) {}

  const bundle = {
    app: 'kiboto',
    format: 'kiboto-theme',
    version: 1,
    exported_at: new Date().toISOString(),
    theme: state.desktopTheme || 'lagoon',
    custom_accent: state.desktopCustomAccent || '',
    look: loadLook(), // APP-B; an older Kiboto reads theme and custom_accent
    glass: {
      blur: savedBlur,
      opacity: savedOpacity,
      radius: savedRadius,
      glow: savedGlow,
    },
    wallpaper: {
      // Only built-in names may travel in a theme file, never a private picture's URL.
      preset: readChoice().startsWith('preset:scenic-collection-') ? readChoice() : undefined,
      active_file:
        (typeof localStorage !== 'undefined' ? localStorage.getItem('kiboto_active_wallpaper') : null) || null,
      dim: savedDim,
      blur: savedBlurWp,
    },
    dock: {
      position: savedDockPos,
      size: savedDockSize,
      magnification: savedDockMag,
      scale: savedDockScale,
      autohide: savedDockAutoHide,
    },
    performance: {
      eco_mode: savedEco,
    },
  };

  const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `kiboto-theme-${state.desktopTheme || 'lagoon'}-${Date.now().toString(36)}.kiboto-theme.json`;
  document.body.appendChild(a);
  a.click();
  URL.revokeObjectURL(url);
  a.remove();
  showToast(t('settings.theme_exported', 'Theme exported successfully!'), 'success');
}

/** Appearance's resets change a person's look at once: each asks first, saying what goes back
 *  (Settings audit). The red button says "Reset". */
function askReset(title, msg, go) {
  showDangerConfirm(title, msg, go, null, { okText: t('settings.reset_ok', 'Reset') });
}

/** A saved look replaces the person's own at once, with no Undo: asked first (Settings audit). */
export function importThemeBundle(file) {
  if (!file) return;
  const reader = new FileReader();
  reader.onload = (e) => {
    let data;
    try {
      data = JSON.parse(String(e.target.result));
      if (!data || (!['kiboto-theme', OLD_THEME_FORMAT].includes(data.format) && !data.theme)) {
        throw new Error('Invalid theme file format. Expected a .kiboto-theme.json bundle.');
      }
    } catch (err) {
      showToast(t('settings.theme_import_failed', 'Failed to import theme: ') + err.message, 'error');
      return;
    }
    showDangerConfirm(
      t('settings.theme_use_title', 'Use this saved look?'),
      t(
        'settings.theme_use_msg',
        'The look in {file} replaces yours: theme and colour, effects, wallpaper dimming and the dock. Export yours first to keep it.',
        { file: file.name || '' }
      ),
      () => applyThemeBundle(data),
      null,
      { okText: t('settings.theme_use_ok', 'Use this look') }
    );
  };
  reader.readAsText(file);
}

/** Applies a checked theme file's look, glass, readability, dock and eco mode. */
export function applyThemeBundle(data) {
  try {
    // Snapshot current state for undo
    takeAppearanceSnapshot();

    // Apply theme
    const targetTheme = data.look?.theme || data.theme || 'lagoon';
    const targetAccent = data.custom_accent !== undefined ? data.custom_accent : '';
    if (data.look) storeLook(normalizeLook(data.look));
    applyDesktopTheme(targetTheme, targetAccent);
    saveDesktopThemeToServer(targetTheme, targetAccent);

    // Apply glass
    if (data.glass) {
      applyGlassSettings(
        data.glass.blur ?? 24,
        data.glass.opacity ?? 72,
        data.glass.radius ?? '12px',
        data.glass.glow ?? false,
        true
      );
    }

    // Apply wallpaper readability
    if (data.wallpaper) {
      const preset = data.wallpaper.preset;
      if (collections.some(({ id }) => 'preset:' + collectionPicture(id) === preset)) usePicture(preset);
      applyWallpaperReadability(data.wallpaper.dim ?? 15, data.wallpaper.blur ?? 0, true);
    }

    // Apply dock settings
    if (data.dock) {
      applyDockSettings(
        data.dock.position || 'bottom',
        data.dock.magnification !== false && data.dock.magnification !== 'false',
        typeof data.dock.scale === 'number' ? data.dock.scale : 1.45,
        data.dock.size || 'medium',
        data.dock.autohide === true,
        true
      );
    }

    // Apply eco mode
    if (data.performance) {
      const isEco = !!data.performance.eco_mode;
      if (isEco) document.body.setAttribute('data-performance-mode', 'eco');
      else document.body.removeAttribute('data-performance-mode');
      try {
        localStorage.setItem('kiboto_eco_mode', isEco ? 'true' : 'false');
      } catch (err) {}
      /** @type {any} */ (window).syncWindowStyleUI?.();
    }

    syncDesktopThemeUI();
    if (typeof window.syncDesktopTwinPreview === 'function') {
      window.syncDesktopTwinPreview({ theme: targetTheme, accent: targetAccent });
    }

    showToast(t('settings.theme_imported', 'Theme imported successfully!'), 'success');
  } catch (err) {
    showToast(t('settings.theme_import_failed', 'Failed to import theme: ') + err.message, 'error');
  }
}

function takeAppearanceSnapshot() {
  try {
    _appearanceUndoSnapshot = {
      look: loadLook(),
      theme: state.desktopTheme || 'lagoon',
      customAccent: state.desktopCustomAccent || '',
      glassBlur: localStorage.getItem('kiboto_glass_blur'),
      glassOpacity: localStorage.getItem('kiboto_glass_opacity'),
      windowRadius: localStorage.getItem('kiboto_window_radius'),
      windowGlow: localStorage.getItem('kiboto_window_glow'),
      wallpaperDim: localStorage.getItem('kiboto_wallpaper_dim'),
      wallpaperBlur: localStorage.getItem('kiboto_wallpaper_blur'),
      wallpaperMotion: localStorage.getItem('kiboto_wallpaper_motion'),
      wallpaperChoice: readChoice(),
      dockPos: localStorage.getItem('kiboto_dock_position'),
      dockSize: localStorage.getItem('kiboto_dock_size'),
      dockMag: localStorage.getItem('kiboto_dock_magnification'),
      dockScale: localStorage.getItem('kiboto_dock_scale'),
      dockAutoHide: localStorage.getItem('kiboto_dock_autohide'),
      ecoMode: localStorage.getItem('kiboto_eco_mode'),
    };
  } catch (e) {}
}

/** Reset desktop (APP-C): the dock back to its defaults, with Undo. The look is reset on its own. */
export function restoreDesktopDefaultsWithUndo() {
  takeAppearanceSnapshot();
  applyDockSettings('bottom', true, 1.45, 'medium', false, true); // the dock's own defaults
  clearTimeout(_appearanceUndoTimer);
  showActionToast(
    t('settings.desktop_reset', 'The desktop is back to its defaults.'),
    `↺ ${t('settings.undo_10s', 'Undo (10 s)')}`,
    () => {
      const snap = _appearanceUndoSnapshot;
      if (!snap) return;
      applyDockSettings(
        snap.dockPos || 'bottom',
        snap.dockMag !== 'false',
        snap.dockScale ? parseFloat(snap.dockScale) : 1.45,
        snap.dockSize || 'medium',
        snap.dockAutoHide === 'true',
        true
      );
    }
  );
}

/** Reset look (APP-C): mode, theme, tint, accent, glass, wallpaper readability and eco mode, with Undo. */
export function restoreAppearanceDefaultsWithUndo() {
  takeAppearanceSnapshot();

  // 1. Reset the look: Lagoon, dark, Subtle, the theme's own colour
  storeLook(DEFAULT_LOOK);
  applyDesktopTheme(DEFAULT_LOOK.theme, '');
  saveLookToAccount(DEFAULT_LOOK);

  // 2. Reset glass
  applyGlassSettings(24, 72, '12px', false, true);

  if (readChoice().startsWith('preset:scenic-collection-')) usePicture('');
  // 3. Reset wallpaper readability & live wallpaper motion
  applyWallpaperReadability(15, 0, true);
  try {
    localStorage.setItem('kiboto_wallpaper_motion', 'gentle');
  } catch (err) {}
  KibotoEventBus.emit('desktop-prefs:changed');
  import('./wallpaper-pane.js').then((m) => m.syncWallpaperMotionUI()).catch(() => {});
  if (document.querySelector('.kb-live-wp')) {
    import('./wallpaper-live.js').then((m) => m.syncLiveWallpaperState()).catch(() => {});
  }

  // 5. Reset eco mode
  document.body.removeAttribute('data-performance-mode');
  try {
    localStorage.removeItem('kiboto_eco_mode');
  } catch (err) {}
  /** @type {any} */ (window).syncWindowStyleUI?.();

  syncDesktopThemeUI();
  if (typeof window.syncDesktopTwinPreview === 'function') {
    window.syncDesktopTwinPreview({
      theme: 'lagoon',
      accent: '',
      wallpaperDim: 15,
      wallpaperBlur: 0,
      dockPos: 'bottom',
    });
  }

  // Show 10s undo toast
  clearTimeout(_appearanceUndoTimer);
  showActionToast(
    t('settings.appearance_reset', 'Appearance reset to factory defaults'),
    `↺ ${t('settings.undo_10s', 'Undo (10 s)')}`,
    () => {
      if (!_appearanceUndoSnapshot) return;
      const snap = _appearanceUndoSnapshot;
      if (snap.look) storeLook(snap.look);
      applyDesktopTheme(snap.theme, snap.customAccent);
      if (!readChoice() && snap.wallpaperChoice?.startsWith('preset:scenic-collection-'))
        usePicture(snap.wallpaperChoice);
      saveDesktopThemeToServer(snap.theme, snap.customAccent);

      applyGlassSettings(
        snap.glassBlur !== null ? parseInt(snap.glassBlur, 10) : 24,
        snap.glassOpacity !== null ? parseInt(snap.glassOpacity, 10) : 72,
        snap.windowRadius || '12px',
        snap.windowGlow === 'true',
        true
      );

      applyWallpaperReadability(
        snap.wallpaperDim !== null ? parseInt(snap.wallpaperDim, 10) : 15,
        snap.wallpaperBlur !== null ? parseFloat(snap.wallpaperBlur) : 0,
        true
      );
      try {
        if (snap.wallpaperMotion === null || snap.wallpaperMotion === undefined) {
          localStorage.removeItem('kiboto_wallpaper_motion');
        } else {
          localStorage.setItem('kiboto_wallpaper_motion', snap.wallpaperMotion);
        }
      } catch (e) {}
      KibotoEventBus.emit('desktop-prefs:changed');
      import('./wallpaper-pane.js').then((m) => m.syncWallpaperMotionUI()).catch(() => {});
      if (document.querySelector('.kb-live-wp')) {
        import('./wallpaper-live.js').then((m) => m.syncLiveWallpaperState()).catch(() => {});
      }

      if (snap.ecoMode === 'true') {
        document.body.setAttribute('data-performance-mode', 'eco');
        try {
          localStorage.setItem('kiboto_eco_mode', 'true');
        } catch (e) {}
        /** @type {any} */ (window).syncWindowStyleUI?.();
      }
      syncDesktopThemeUI();
      showToast(t('settings.theme_restored', 'Appearance settings restored!'), 'success');
    },
    10000
  );
}

// Use the normal per-person wallpaper path. A collection never changes the household default.
function usePicture(choice) {
  storeChoice(choice);
  applyWallpaperChoice(undefined, { force: true });
}

function showCollections(container) {
  const grid = container.querySelector('#look-collections');
  if (!grid || grid.childElementCount) return;
  const chosen = loadLook().theme;
  for (const { id, name } of collections) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn-pill-toggle desktop-theme-preset look-collection';
    button.dataset.themeId = id;
    button.setAttribute('role', 'radio');
    button.setAttribute('aria-checked', String(chosen === id));
    const art = document.createElement('img');
    art.alt = '';
    art.loading = 'lazy';
    art.decoding = 'async';
    art.src = '/wallpapers/thumbs/' + collectionPicture(id) + '.webp';
    const text = document.createElement('span');
    text.dataset.i18n = 'look.theme_' + id;
    text.textContent = t(text.dataset.i18n, name);
    button.append(art, text);
    grid.append(button);
  }
}

function chooseCollection(item, before) {
  const session = appearanceSession;
  const prev = readChoice();
  const picture = 'preset:' + collectionPicture(item.id);
  const keep = /** @type {HTMLInputElement|null} */ ($('look-keep-picture'))?.checked;
  const mode = ['auto', 'sun'].includes(before.mode) ? before.mode : item.mode;
  const applied = updateLook({ theme: item.id, mode, accent: '', wallpaperAccent: false, tint: 0 });
  if (!keep) usePicture(picture);
  showActionToast(
    t('look.collection_applied', 'Applied {theme}', { theme: t('look.theme_' + item.id, item.name) }),
    t('look.undo', 'Undo'),
    () => {
      const current = loadLook();
      if (session !== appearanceSession || current.theme !== item.id) return;
      // Only reverse fields that still have the values set by this choice.
      const restore = Object.fromEntries(
        Object.keys(applied)
          .filter((key) => current[key] === applied[key])
          .map((key) => [key, before[key]])
      );
      updateLook(restore);
      if (!keep && readChoice() === picture) usePicture(prev);
    }
  );
}

/** Choosing a theme gives back the theme's own colour; a person's own accent comes back with Undo. */
export function chooseTheme(themeId) {
  const before = loadLook();
  const item = collectionFor(themeId);
  if (item) {
    // Clicking the checked radio must not undo a later change of wallpaper, accent or mode.
    if (before.theme !== themeId) chooseCollection(item, before);
    return;
  }
  updateLook({ theme: themeId, accent: '' });
  if (before.accent) {
    const session = appearanceSession;
    showActionToast(
      t('look.accent_reset', 'Using {theme}\u2019s own colour', {
        theme: t('look.theme_' + themeId, THEME_NAMES[themeId] || themeId),
      }),
      t('look.undo', 'Undo'),
      () => {
        if (session === appearanceSession) updateLook({ accent: before.accent });
      }
    );
  }
}

export function initDesktopThemeControls() {
  const container = $('mgmt-pane-theme');
  if (!container || container.dataset.lookReady) return;
  container.dataset.lookReady = '1';
  showCollections(container);
  $('look-picture-only')?.addEventListener('click', () => {
    const gallery = $('mgmt-pane-wallpaper');
    gallery?.scrollIntoView?.({ block: 'nearest' });
    gallery?.querySelector('.wallpaper-cat-pill.active')?.focus({ preventScroll: true });
  });
  const themePresets = Array.from(container.querySelectorAll('.desktop-theme-preset'));
  const chosen = loadLook().theme;
  themePresets.forEach((btn, idx) => {
    btn.tabIndex = btn.dataset.themeId === chosen ? 0 : -1;
    btn.addEventListener('click', () => {
      const themeId = btn.dataset.themeId;
      if (!themeId) return;
      chooseTheme(themeId);
    });

    btn.addEventListener('keydown', (e) => {
      let targetBtn = null;
      if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
        e.preventDefault();
        targetBtn = themePresets[(idx + 1) % themePresets.length];
      } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
        e.preventDefault();
        targetBtn = themePresets[(idx - 1 + themePresets.length) % themePresets.length];
      }
      if (targetBtn) {
        targetBtn.focus();
        targetBtn.click();
      }
    });
  });

  container.querySelectorAll('[data-look-mode]').forEach((btn) => {
    btn.addEventListener('click', () => updateLook({ mode: btn.getAttribute('data-look-mode') }));
  });
  $('look-true-black')?.addEventListener('change', (e) =>
    updateLook({ trueBlack: /** @type {HTMLInputElement} */ (e.target).checked })
  );
  const tint = /** @type {HTMLInputElement | null} */ ($('look-tint'));
  tint?.addEventListener('input', () => updateLook({ tint: Number(tint.value) / 100 }));

  const picker = $('desktop-custom-color-picker');
  if (picker) {
    picker.addEventListener('input', (e) => {
      const hex = /** @type {HTMLInputElement} */ (e.target).value;
      applyDesktopTheme(state.desktopTheme, hex);
      syncDesktopThemeUI();
    });
    picker.addEventListener('change', (e) => {
      const hex = /** @type {HTMLInputElement} */ (e.target).value;
      ownAccent();
      applyDesktopTheme(state.desktopTheme, hex);
      saveDesktopThemeToServer(state.desktopTheme, hex);
      syncDesktopThemeUI();
    });
  }

  container.querySelectorAll('.desktop-color-chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      const color = chip.dataset.color;
      if (!color) return;
      ownAccent();
      applyDesktopTheme(state.desktopTheme, color);
      saveDesktopThemeToServer(state.desktopTheme, color);
      syncDesktopThemeUI();
    });
  });

  const resetBtn = $('desktop-theme-reset-accent-btn');
  if (resetBtn) {
    resetBtn.addEventListener(
      'click',
      () =>
        // already the theme's colour: nothing to ask
        (state.desktopCustomAccent || loadLook().accent) &&
        askReset(
          t('settings.reset_accent_title', 'Back to the theme colour?'),
          t('settings.reset_accent_msg', 'The colour you chose goes, and the theme shows its own colour again.'),
          () => {
            ownAccent();
            applyDesktopTheme(state.desktopTheme, '');
            saveDesktopThemeToServer(state.desktopTheme, '');
            syncDesktopThemeUI();
          }
        )
    );
  }

  // "Match my wallpaper" (APP-D): on, the wallpaper's colour becomes the accent now and at each change
  const follow = /** @type {HTMLInputElement | null} */ ($('look-wallpaper-accent'));
  follow?.addEventListener('change', () => {
    updateLook({ wallpaperAccent: follow.checked });
    if (follow.checked)
      import('./wallpaper-accent.js').then((m) => m.followWallpaper()).then(() => syncDesktopThemeUI());
  });

  // Hook Palette Extractor
  const extractBtn = $('extract-palette-btn');
  if (extractBtn) {
    extractBtn.addEventListener('click', () => {
      sampleWallpaperPalette();
    });
  }

  // Hook Theme Export
  const exportBtn = $('theme-export-btn');
  if (exportBtn) {
    exportBtn.addEventListener('click', () => {
      exportThemeBundle();
    });
  }

  // Hook Theme Import
  const importBtn = $('theme-import-btn');
  const importFileInput = /** @type {HTMLInputElement} */ ($('theme-import-file'));
  if (importBtn && importFileInput) {
    importBtn.addEventListener('click', () => {
      importFileInput.click();
    });
    importFileInput.addEventListener('change', (e) => {
      const file =
        /** @type {HTMLInputElement} */ (e.target).files && /** @type {HTMLInputElement} */ (e.target).files[0];
      if (file) {
        importThemeBundle(file);
        importFileInput.value = '';
      }
    });
  }

  // Hook Restore Defaults with Undo
  const resetAllBtn = $('theme-reset-all-btn');
  if (resetAllBtn) {
    resetAllBtn.addEventListener('click', () =>
      askReset(
        t('settings.reset_look_title', 'Reset the look?'),
        t(
          'settings.reset_look_msg',
          "Theme, mode and colour, the effects, wallpaper dimming and the energy-saving window style go back to Kiboto's defaults. You can undo it for 10 seconds."
        ),
        restoreAppearanceDefaultsWithUndo
      )
    );
  }
  $('desktop-reset-btn')?.addEventListener('click', () =>
    askReset(
      t('settings.reset_desktop_title', 'Reset the desktop?'),
      t(
        'settings.reset_desktop_msg',
        "The dock's place, size, magnifying and hiding go back to Kiboto's defaults. You can undo it for 10 seconds."
      ),
      restoreDesktopDefaultsWithUndo
    )
  );

  KibotoEventBus.on('desktop_theme:changed', () => {
    syncDesktopThemeUI();
  });

  syncDesktopThemeUI();
}

// --- Simple LCD Screen Themer (Hardware Settings -> Dashboard Layout) ---
export function syncLcdThemeUI() {
  const curTheme = state.lcdTheme || 'cyber';
  const curAccent = state.lcdCustomAccent || '';
  const curClarity = state.lcdTextClarity !== false;

  document.querySelectorAll('.lcd-theme-chip').forEach((chip) => {
    const isThis = chip.dataset.lcdTheme === curTheme;
    chip.classList.toggle('active', isThis);
    if (isThis) {
      chip.setAttribute('aria-pressed', 'true');
    } else {
      chip.setAttribute('aria-pressed', 'false');
    }
  });

  const badge = $('lcd-theme-active-badge');
  if (badge) {
    const localized = t('settings.theme_' + curTheme, THEME_NAMES[curTheme] || curTheme.toUpperCase());
    badge.textContent = localized;
    badge.style.setProperty('--badge-colour', curAccent || 'var(--brand, #33cdb8)');
    badge.style.borderColor = curAccent || 'var(--brand, #33cdb8)';
  }

  const picker = /** @type {HTMLInputElement} */ ($('lcd-custom-color-picker'));
  const hexVal = $('lcd-custom-hex-val');
  if (picker && curAccent) {
    picker.value = curAccent;
  }
  if (hexVal) {
    hexVal.textContent = (
      curAccent ||
      (curTheme === 'amber'
        ? '#ffbe40'
        : curTheme === 'emerald'
          ? '#3bf58b'
          : curTheme === 'sapphire'
            ? '#38bdf8'
            : curTheme === 'amethyst'
              ? '#c084fc'
              : curTheme === 'crimson'
                ? '#fb7185'
                : '#33cdb8')
    ).toUpperCase();
  }

  const clarityToggle = /** @type {HTMLInputElement} */ ($('lcd-text-clarity-toggle'));
  if (clarityToggle) {
    clarityToggle.checked = curClarity;
  }
}

export function initLcdThemeControls() {
  const container = $('sec-lcd-theme') || document.querySelector('[data-layout-card-id="sec-lcd-theme"]');
  if (!container) return;

  container.querySelectorAll('.lcd-theme-chip').forEach((btn) => {
    btn.addEventListener('click', () => {
      const themeId = btn.dataset.lcdTheme;
      if (!themeId) return;
      applyLcdTheme(themeId, state.lcdCustomAccent, state.lcdTextClarity);
      saveLcdThemeToServer(themeId, state.lcdCustomAccent, state.lcdTextClarity);
      syncLcdThemeUI();
    });
  });

  const picker = $('lcd-custom-color-picker');
  if (picker) {
    picker.addEventListener('input', (e) => {
      const hex = /** @type {HTMLInputElement} */ (e.target).value;
      applyLcdTheme(state.lcdTheme, hex, state.lcdTextClarity);
      syncLcdThemeUI();
    });
    picker.addEventListener('change', (e) => {
      const hex = /** @type {HTMLInputElement} */ (e.target).value;
      applyLcdTheme(state.lcdTheme, hex, state.lcdTextClarity);
      saveLcdThemeToServer(state.lcdTheme, hex, state.lcdTextClarity);
      syncLcdThemeUI();
    });
  }

  const resetBtn = $('lcd-reset-accent-btn');
  if (resetBtn) {
    resetBtn.addEventListener('click', () => {
      applyLcdTheme(state.lcdTheme, '', state.lcdTextClarity);
      saveLcdThemeToServer(state.lcdTheme, '', state.lcdTextClarity);
      syncLcdThemeUI();
    });
  }

  const clarityToggle = $('lcd-text-clarity-toggle');
  if (clarityToggle) {
    clarityToggle.addEventListener('change', (e) => {
      const enabled = /** @type {HTMLInputElement} */ (e.target).checked;
      applyLcdTheme(state.lcdTheme, state.lcdCustomAccent, enabled);
      saveLcdThemeToServer(state.lcdTheme, state.lcdCustomAccent, enabled);
      syncLcdThemeUI();
    });
  }

  KibotoEventBus.on('lcd_theme:changed', () => {
    syncLcdThemeUI();
  });

  syncLcdThemeUI();
}

export function syncLcdStyleUI() {
  const container = $('sec-lcd-style') || document.querySelector('[data-layout-card-id="sec-lcd-style"]');
  if (!container) return;
  const curStyle = state.screenLayoutStyle || 'classic';
  container.querySelectorAll('.lcd-style-chip').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.screenStyle === curStyle);
  });
  const badge = $('lcd-style-active-badge');
  if (badge) {
    if (curStyle === 'streamline') {
      badge.textContent = t('stg.streamline', 'STREAMLINE BIG IP');
    } else {
      badge.textContent = t('stg.classic', 'Classic cards');
    }
  }
}

export function initLcdStyleControls() {
  const container = $('sec-lcd-style') || document.querySelector('[data-layout-card-id="sec-lcd-style"]');
  if (!container) return;

  container.querySelectorAll('.lcd-style-chip').forEach((btn) => {
    btn.addEventListener('click', () => {
      const style = btn.dataset.screenStyle;
      if (!style) return;
      setScreenLayoutStyle(style);
      syncLcdStyleUI();
    });
  });

  KibotoEventBus.on('screen:layout_style_changed', () => {
    syncLcdStyleUI();
  });

  syncLcdStyleUI();
}

// Backward compatibility alias
export function syncThemeSettingsUI() {
  syncDesktopThemeUI();
  syncLcdThemeUI();
  syncLcdStyleUI();
}

// Look is also opened on phones, where desktop idle initialization never runs.
onManagementDom(initDesktopThemeControls, 'mgmt-sec-wallpaper');

export function initThemeControls() {
  initLcdThemeControls();
}

export function gatherClientPreferences() {
  const prefs = {};
  if (typeof localStorage === 'undefined') return prefs;
  for (let i = 0; i < localStorage.length; i++) {
    const key = localStorage.key(i);
    if (!key) continue;
    // Exclude volatile session tokens and temporary caches
    if (
      key === 'kiboto_token' ||
      key === 'kiboto_signed_in' ||
      key.startsWith('kiboto_weather_cache_') ||
      key.startsWith('kiboto_holiday_cache_')
    ) {
      continue;
    }
    // Capture all Kiboto desktop configurations, window positions, widgets, dock pinned apps, themes, and layout locks
    if (key.startsWith('kiboto_') || key.startsWith('lcd_') || key === 'screen_layout_style') {
      prefs[key] = localStorage.getItem(key);
    }
  }
  return prefs;
}

export function applyClientPreferences(prefs) {
  if (!prefs || typeof prefs !== 'object' || typeof localStorage === 'undefined') return;
  Object.entries(prefs).forEach(([key, v]) => {
    const k = settingKey(key);
    if (k === 'kiboto_token' || k === 'kiboto_signed_in') return;
    try {
      localStorage.setItem(k, typeof v === 'string' ? v : JSON.stringify(v));
    } catch (e) {
      console.warn('[BACKUP] Failed restoring preference key:', k, e);
    }
  });
  if (prefs.screen_layout_style) {
    setScreenLayoutStyle(prefs.screen_layout_style, false);
  }
}

export async function syncClientPreferencesFromServerIfEmpty() {
  if (typeof localStorage === 'undefined' || typeof window === 'undefined') return;
  // If user has no desktop widgets or theme configured locally, hydrate from server DATA_DIR
  const hasLocal = localStorage.getItem('kiboto_desktop_widgets_config') || localStorage.getItem('lcd_theme');
  if (!hasLocal) {
    try {
      const token = auth.getToken();
      const res = await window.fetch('/api/system/client-preferences', {
        headers: { ...(token ? { 'Authorization': `Bearer ${token}` } : {}), ...pageHeaders() },
      });
      if (res.ok) {
        const data = await res.json();
        if (data.preferences && Object.keys(data.preferences).length > 0) {
          // the household's copy never replaces a person's own desktop, which follows their account
          applyClientPreferences(
            Object.fromEntries(Object.entries(data.preferences).filter(([k]) => !DESKTOP_KEYS.includes(settingKey(k))))
          );
          if (
            !hasOwnLook() &&
            (data.preferences.desktop_theme || data.preferences.desktop_custom_accent !== undefined)
          ) {
            applyDesktopTheme(
              data.preferences.desktop_theme || state.desktopTheme,
              data.preferences.desktop_custom_accent !== undefined
                ? data.preferences.desktop_custom_accent
                : state.desktopCustomAccent
            );
          }
          if (
            data.preferences.lcd_theme ||
            data.preferences.lcd_custom_accent !== undefined ||
            data.preferences.lcd_text_clarity !== undefined
          ) {
            applyLcdTheme(
              data.preferences.lcd_theme || state.lcdTheme,
              data.preferences.lcd_custom_accent !== undefined
                ? data.preferences.lcd_custom_accent
                : state.lcdCustomAccent,
              data.preferences.lcd_text_clarity !== undefined
                ? data.preferences.lcd_text_clarity !== 'false'
                : state.lcdTextClarity
            );
          }
        }
      }
    } catch {
      // Quiet fail if network/auth offline
    }
  }
}

// Optional passphrase for configuration backups (AES-256-GCM). Resolves to the
// passphrase, '' for an unencrypted backup, or null when the user cancels.
function askBackupPassphrase(title, msg, allowEmpty) {
  return new Promise((resolve) => {
    showPromptToast(
      title,
      msg,
      '',
      (value) => {
        const v = (value || '').trim();
        if (!v && !allowEmpty) return resolve(null);
        if (v && v.length < 8) {
          showToast(t('toast.use_a_passphrase_of_at_least', 'Use a passphrase of at least 8 characters.'), 'error');
          return resolve(null);
        }
        resolve(v);
      },
      () => resolve(null),
      {
        inputType: 'password',
        placeholder: allowEmpty
          ? t('stg.no_encryption_hint', 'Leave empty for no encryption')
          : t('backup.f_passphrase', 'Backup passphrase'),
      }
    );
  });
}

const BACKUP_MAGIC = 'KIBOBAK2';

async function isEncryptedBackup(file) {
  try {
    const head = await file.slice(0, BACKUP_MAGIC.length).text();
    return head === BACKUP_MAGIC || head === OLD_BACKUP_MAGIC;
  } catch (e) {
    return false;
  }
}

/**
 * The card that says a settings backup is waiting, with "Restart now" and "Discard" (SET-06, the
 * ). Hidden while none waits, and for people who may not restore.
 */
export async function renderStagedRestore() {
  const card = document.getElementById('restore-staged-card');
  if (!card) return null;
  let info;
  try {
    info = await api.get('/api/system/restore/staged');
  } catch {
    card.hidden = true;
    return null;
  }
  card.hidden = !info.staged;
  if (!info.staged) return info;
  card.innerHTML = `
    <div class="bk-staged-text"><strong>${escapeHtml(t('settings.staged_title', 'A settings backup is ready'))}</strong>
      <span>${escapeHtml(t('settings.staged_msg', 'Uploaded {when}. It is applied when Kiboto restarts, and then replaces people, passwords, two-step sign-in, shares and cloud keys with the ones in it. What you change until then is lost.', { when: formatDateTime(info.at) }))}</span>
      ${info.error ? `<span class="fw-error" role="alert">${escapeHtml(t('settings.staged_failed', 'It could not be applied at the last start, and nothing of it is in place: {why}', { why: info.error }))}</span>` : ''}</div>
    <button type="button" class="btn-pill-toggle is-danger is-small" data-staged="apply">${escapeHtml(t('settings.staged_apply', 'Restart now'))}</button>
    <button type="button" class="btn-pill-toggle is-small" data-staged="discard">${escapeHtml(t('settings.staged_discard', 'Discard'))}</button>`;
  card.querySelector('[data-staged="apply"]')?.addEventListener('click', async () => {
    try {
      const r = await api.post('/api/system/restore/apply', {});
      if (r.restarting) {
        card.textContent = t(
          'settings.staged_restarting',
          'Kiboto is restarting to apply the backup. This page reloads by itself; then sign in with the password from the backup.'
        );
        const { waitForRestart } = await import('./restore-box.js');
        waitForRestart();
      } else {
        showToast(
          t(
            'settings.staged_restart_yourself',
            'Kiboto cannot restart itself here. Restart its container to apply the backup.'
          ),
          'warn'
        );
      }
    } catch (err) {
      if (err?.error !== 'cancelled') showToast(err.message || String(err), 'error');
    }
  });
  card.querySelector('[data-staged="discard"]')?.addEventListener('click', async () => {
    try {
      await api.delete('/api/system/restore/staged');
      showToast(t('settings.staged_discarded', 'The backup was discarded. Your settings stay as they are.'), 'info');
    } catch (err) {
      showToast(err.message || String(err), 'error');
    }
    renderStagedRestore();
  });
  return info;
}

export function initSystemTab() {
  if (typeof renderApiTokens !== 'undefined') renderApiTokens();
  renderStagedRestore();
  syncClientPreferencesFromServerIfEmpty();
  const btnDownload = /** @type {HTMLButtonElement} */ (document.getElementById('btn-backup-download'));
  if (btnDownload) {
    btnDownload.addEventListener('click', async () => {
      const origHtml = btnDownload.innerHTML;
      // always encrypted: the plain file held the keys of every
      // off-site backup and the cloud accounts
      const passphrase = await askBackupPassphrase(
        t('settings.backup_pass_title', 'A passphrase for this backup'),
        t(
          'settings.backup_pass_msg',
          'The backup holds people and their password hashes, the server’s secret key, the keys of your off-site backups and your cloud accounts, so it is always encrypted. Choose a passphrase of at least 8 characters and keep it somewhere other than this Kiboto: without it the backup cannot be restored.'
        ),
        false
      );
      if (!passphrase) return;
      try {
        btnDownload.disabled = true;
        btnDownload.innerHTML = `<span class="spinner-inline"></span> ${t('settings.generating_backup', 'Generating backup…')}`;

        // 1. Gather all client settings from localStorage and sync to server
        const prefs = gatherClientPreferences();
        const token = auth.getToken();
        try {
          await window.fetch('/api/system/client-preferences', {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              ...(token ? { 'Authorization': `Bearer ${token}` } : {}),
              ...pageHeaders(),
            },
            body: JSON.stringify(prefs),
          });
        } catch (syncErr) {
          console.warn('[BACKUP] Client preferences pre-backup sync warning:', syncErr);
        }

        // 2. Fetch the backup archive stream (encrypted when a passphrase was given)
        const res = await apiFetch('/api/system/backup', { method: 'POST', body: { passphrase } });
        if (!res.ok) throw await ApiError.from(res);

        const blob = await res.blob();
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.style.display = 'none';
        a.href = url;

        const disposition = res.headers.get('content-disposition');
        let filename = `kiboto_settings_${new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)}.kibak`;
        if (disposition && disposition.includes('filename=')) {
          filename = disposition.split('filename=')[1].replace(/["']/g, '').trim();
        }
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        window.URL.revokeObjectURL(url);
        a.remove();
        showToast(t('settings.backup_success', 'Configuration backup downloaded successfully!'), 'success');
      } catch (err) {
        showToast(t('settings.backup_failed', 'Backup generation failed: ') + err.message, 'error');
      } finally {
        btnDownload.disabled = false;
        btnDownload.innerHTML = origHtml;
      }
    });
  }

  const uploadInput = /** @type {HTMLInputElement} */ (document.getElementById('backup-upload-input'));
  if (uploadInput) {
    uploadInput.addEventListener('change', async (e) => {
      const file = /** @type {HTMLInputElement} */ (e.target).files[0];
      if (!file) return;
      if (!['.zip', '.kibak', OLD_SETTINGS_EXT].some((ext) => file.name.endsWith(ext))) {
        showToast(
          t('toast.please_choose_a_kiboto_backup_zip', 'Please choose a Kiboto backup (.zip or .kibak).'),
          'error'
        );
        uploadInput.value = '';
        return;
      }
      let restorePassphrase = '';
      if (await isEncryptedBackup(file)) {
        restorePassphrase = await askBackupPassphrase(
          t('settings.restore_pass_title', 'Encrypted backup'),
          t('settings.restore_pass_msg', 'Enter the passphrase this backup was made with.'),
          false
        );
        if (restorePassphrase === null) {
          uploadInput.value = '';
          return;
        }
      }
      showConfirmToast(
        t('settings.restore_confirm_title', 'Restore configuration'),
        t(
          'settings.restore_confirm_desc',
          'Restore this settings backup? It replaces people, passwords, two-step sign-in, shares, apps’ settings and cloud keys with the ones in the file. It is checked now and applied when Kiboto restarts; you choose when.'
        ),
        async () => {
          try {
            const res = await sendRestore(file, restorePassphrase);
            if (!res) return; // the password was not typed: nothing was sent
            if (!res.ok) throw await ApiError.from(res);
            const data = await res.json();

            // Restore client preferences to browser localStorage if bundled
            if (data.client_preferences && typeof data.client_preferences === 'object') {
              applyClientPreferences(data.client_preferences);
            }

            // Nothing is applied yet: the server keeps the checked backup for the next start. The
            // page said the restore had succeeded and reloaded into unchanged settings,
            // and the backup then replaced everything at some later restart (SET-06).
            showToast(
              t('settings.restore_ready', 'The backup is checked and ready. It is applied when Kiboto restarts.'),
              'success'
            );
            renderStagedRestore();
          } catch (err) {
            showToast(t('settings.restore_failed', 'Restore failed: ') + err.message, 'error');
          } finally {
            uploadInput.value = '';
          }
        }
      );
    });
  }
}

/**
 * Uploads a settings backup to be applied at the next start. On Kiboto OS the server first asks for
 * your own password (409 admin_password_needed): the root service checks it and then takes the
 * restored administrators. The last Response, or null when the password was not typed.
 * @param {Blob} file
 * @param {string} passphrase the encrypted backup's, or ''
 * @param {typeof apiFetch} [send]
 * @returns {Promise<Response | null>}
 */
export function sendRestore(file, passphrase, send = apiFetch) {
  return withOwnPassword((extra) =>
    send('/api/system/restore', {
      method: 'POST',
      body: file,
      confirmed: true,
      headers: {
        ...(passphrase ? { 'X-Backup-Passphrase': passphrase } : {}),
        ...(extra.current_password ? { 'X-Current-Password': extra.current_password } : {}), // gitleaks:allow (typed)
      },
    })
  );
}

// This module loads after the first paint, often after DOMContentLoaded has fired: a listener
// added then never runs (the API token Generate button did nothing in Safari)
function whenDomReady(fn) {
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fn, { once: true });
  else fn();
}

whenDomReady(() => {
  onManagementDom(initSystemTab);
});

/** One token's row: name, what it may reach, and when and by which client it was last used (COMP-06). */
// The kinds a token can be made as (backend/api/system.py TOKEN_PRESETS), to say in the list what
// each one may do (NSEC-2)
/** @type {Array<[string, string[], () => string]>} */
const TOKEN_KINDS = [
  ['files-read', ['shares:read', 'files:read'], () => t('tokens.kind_files_read', 'Read files')],
  [
    'files-write',
    ['shares:read', 'files:read', 'shares:user_write', 'files:write'],
    () => t('tokens.kind_files_write', 'Read and change files'),
  ],
  [
    'monitoring',
    ['system:view', 'hardware:read', 'storage:read'],
    () => t('tokens.kind_monitoring', 'See how the server is doing (monitoring)'),
  ],
  [
    'mcp',
    ['ai:knowledge:read', 'shares:read', 'files:read', 'system:view'],
    () => t('tokens.kind_mcp', 'An AI assistant (MCP): search and read files'),
  ],
];

/** What a token may do, in words: its kind when its rights are one, else how many it holds. */
export function tokenRights(scopes) {
  const have = [...new Set(scopes || [])].sort();
  if (have.includes('*')) return t('tokens.kind_full', 'Everything you can do (only for a tool you trust completely)');
  for (const [, rights, label] of TOKEN_KINDS) {
    if (have.length === rights.length && [...rights].sort().every((r, i) => r === have[i])) return label();
  }
  return t('tokens.kind_custom', '{n, plural, one {# chosen right} other {# chosen rights}}', { n: have.length });
}

/** When a token ends: unused, on its date; in use, it renews itself, so nothing that uses it breaks. */
export function tokenEndsSaid(tok) {
  return t('tokens.ends', 'Ends {when} unless used; renews itself while in use', {
    when: formatDateTime(tok.expires_at),
  });
}

export function tokenRowHtml(tok) {
  const folders = Array.isArray(tok.folders) ? tok.folders : [];
  const reach = folders.length
    ? `${escapeHtml(t('tokens.only_folders', 'Only:'))} ${folders.map((f) => `<span class="kb-tag kb-tag--info is-mono">${escapeHtml(f)}</span>`).join(' ')}`
    : escapeHtml(t('tokens.all_folders', 'All folders the account can open'));
  let used = t('tokens.never_used', 'Never used');
  if (tok.last_used_at) {
    used = t('tokens.last_used', 'Last used {when}', { when: formatDateTime(tok.last_used_at) });
    if (tok.last_used_ip) used += ' ' + t('tokens.last_used_from', 'from {ip}', { ip: tok.last_used_ip });
    if (tok.last_client) used += ' ' + t('tokens.last_client', 'by {client}', { client: tok.last_client });
  }
  return `
    <div class="kb-token-main">
      <div class="is-strong">${escapeHtml(tok.name)}</div>
      <div class="kb-sub is-mono">${escapeHtml(tok.masked_token)}</div>
      <div class="kb-sub" title="${escapeHtml((tok.scopes || []).join(', '))}">${escapeHtml(t('tokens.may', 'May: {what}', { what: tokenRights(tok.scopes) }))}</div>
      <div class="kb-sub">${reach}</div>
      <div class="kb-sub" data-token-used>${escapeHtml(used)}</div>
      ${tok.expires_at ? `<div class="kb-sub" data-token-ends>${escapeHtml(tokenEndsSaid(tok))}</div>` : ''}
    </div>
    <div class="kb-actions"><button type="button" class="btn-rect danger" data-id="${escapeHtml(tok.id)}">${escapeHtml(t('tokens.revoke', 'Revoke'))}</button></div>`;
}

export async function renderApiTokens() {
  const list = document.getElementById('api-tokens-list');
  if (!list) return;

  try {
    const tokens = await api.get('/api/tokens');

    if (tokens.length === 0) {
      list.innerHTML = `<div class="kb-datatable-msg">${escapeHtml(t('tokens.none', 'No API tokens yet.'))}</div>`;
      return;
    }

    list.innerHTML = '';
    tokens.forEach((tok) => {
      const row = document.createElement('div');
      row.className = 'kb-token-row';
      row.innerHTML = tokenRowHtml(tok);
      row.querySelector('button').addEventListener('click', async () => {
        showConfirmToast(
          t('tokens.revoke_title', 'Revoke token'),
          t('tokens.revoke_confirm', 'Revoke the token "{name}"? Anything using it stops working.', { name: tok.name }),
          async () => {
            try {
              await api.delete(`/api/tokens/${tok.id}`);
              renderApiTokens();
            } catch (err) {
              showToast(err.message, 'error');
            }
          }
        );
      });
      list.appendChild(row);
    });
  } catch (err) {
    list.innerHTML = `<div class="kb-datatable-msg is-crit">${escapeHtml(t('tokens.load_failed', "Couldn't load the tokens."))}</div>`;
  }
}

/** The folders typed into the token form: one per line or separated by commas. */
export function parseTokenFolders(text) {
  return String(text || '')
    .split(/[\n,]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/** Ready-to-paste settings for AI clients, with this server's address and the new token (COMP-06). */
export function mcpSnippets(origin, token) {
  const url = `${origin}/api/mcp`;
  const header = `Authorization: Bearer ${token}`;
  return [
    {
      id: 'claude-code',
      label: t('tokens.snippet_claude_code', 'Claude Code (terminal)'),
      text: `claude mcp add --transport http kiboto ${url} --header "${header}"`,
    },
    {
      id: 'cursor',
      label: t('tokens.snippet_cursor', 'Cursor (~/.cursor/mcp.json)'),
      text: JSON.stringify({ mcpServers: { kiboto: { url, headers: { Authorization: `Bearer ${token}` } } } }, null, 2),
    },
    {
      id: 'desktop',
      label: t('tokens.snippet_desktop', 'Claude Desktop and other local-only clients (mcp-remote)'),
      text: JSON.stringify(
        { mcpServers: { kiboto: { command: 'npx', args: ['mcp-remote', url, '--header', header] } } },
        null,
        2
      ),
    },
  ];
}

function showCreatedToken(box, token) {
  const parts = mcpSnippets(window.location.origin, token);
  box.innerHTML = `
    <div class="is-strong">${escapeHtml(t('tokens.created_title', 'Copy the token now'))}</div>
    <div class="kb-sub is-spaced">${escapeHtml(t('tokens.created_hint', 'It is shown only once. Paste it into the app, or use one of these to connect an AI client.'))}</div>
    <div class="kb-token-copy"><code class="is-mono" data-copy-src>${escapeHtml(token)}</code>
      <button type="button" class="btn-pill-toggle" data-copy="token">${escapeHtml(t('tokens.copy', 'Copy'))}</button></div>
    ${parts
      .map(
        (p) => `<div class="kb-sub is-spaced">${escapeHtml(p.label)}</div>
    <div class="kb-token-copy"><pre class="is-mono">${escapeHtml(p.text)}</pre>
      <button type="button" class="btn-pill-toggle" data-copy="${p.id}">${escapeHtml(t('tokens.copy', 'Copy'))}</button></div>`
      )
      .join('')}
    <button type="button" class="btn-pill-toggle" data-token-done>${escapeHtml(t('tokens.done', 'Done'))}</button>`;
  const texts = { token, ...Object.fromEntries(parts.map((p) => [p.id, p.text])) };
  box.querySelectorAll('[data-copy]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      if (await copyTextToClipboard(texts[btn.dataset.copy])) btn.textContent = t('tokens.copied', 'Copied');
    });
  });
  box.querySelector('[data-token-done]').addEventListener('click', () => {
    box.hidden = true;
    box.innerHTML = '';
  });
  box.hidden = false;
}

// The API token form is in Mission Control, inserted when first needed (FE-04)
whenDomReady(() =>
  onManagementDom(() => {
    const btnGen = document.getElementById('btn-generate-token');
    const inputName = /** @type {HTMLInputElement | null} */ (document.getElementById('new-token-name'));
    const inputFolders = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('new-token-folders'));
    const inputKind = /** @type {HTMLSelectElement | null} */ (document.getElementById('new-token-kind'));
    const inputDays = /** @type {HTMLSelectElement | null} */ (document.getElementById('new-token-days'));
    const created = document.getElementById('api-token-created');

    if (btnGen && inputName) {
      btnGen.addEventListener('click', () => {
        const name = inputName.value.trim();
        if (!name) return;
        if (inputKind?.value !== 'full') return generate(name);
        showDangerConfirm(
          t('tokens.full_title', 'Make a token that can do everything?'),
          t(
            'tokens.full_msg',
            'Whatever holds "{name}" can do everything you can: read and delete files, change settings and people, for as long as the token lasts. Give it only to a tool you trust completely.',
            { name }
          ),
          () => generate(name),
          null,
          { okText: t('tokens.full_ok', 'Make the token') }
        );
      });
      async function generate(name) {
        const folders = parseTokenFolders(inputFolders?.value);

        try {
          // NSEC-2: a token gets the rights its app needs, read-only files unless chosen otherwise
          // every token ends: 90 days unless chosen otherwise, at most a year
          const body = {
            name,
            preset: inputKind?.value || 'files-read',
            expires_in_days: Number(inputDays?.value) || 90,
            ...(folders.length ? { folders } : {}),
          };
          const res = await api.post('/api/tokens', body);
          inputName.value = '';
          if (inputFolders) inputFolders.value = '';
          renderApiTokens();
          if (created) showCreatedToken(created, res.token);
        } catch (err) {
          showToast(err.message, 'error');
        }
      }
    }
  })
);
