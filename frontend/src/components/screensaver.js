import '../styles/37-screensaver.css';
/**
 * Kiboto - Consumer-Grade Screensaver & OLED Protection Engine
 * Provides animated screensavers (Matrix Digital Rain, Retro Nixie Clock, Hyperspace Starfield),
 * idle inactivity timers, OLED burn-in drift protection, and wake-to-lock capabilities.
 */
import { onManagementDom } from '../management-dom.js';
import { showDangerConfirm, showToast } from '../toast.js';
import { state } from '../state.js';
import { KibotoEventBus } from '../event-bus.js';

import { t } from '../i18n.js';
import { formatDate, formatTime } from '../format.js';
import { prefersReducedMotion } from '../motion.js';
import { AMOUNTS, RENDERERS, SPEEDS, runArt } from './screensaver-art.js';

/** The styles a person can choose (each one's drawing is in screensaver-art.js). */
export const SCREENSAVER_MODES = Object.keys(RENDERERS);

function isLcdMode() {
  return !!(
    state?.isLcdDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=lcd')) ||
    (typeof document !== 'undefined' && document.body && document.body.classList.contains('lcd-direct'))
  );
}

let _screensaverInitialized = false;
let _screensaverControlsBound = false;
let _isActive = false;
let _isPreview = false;
let _stopArt = null;
let _clockInterval = null;
let _driftInterval = null;
let _lastActivityTime = Date.now();

// Configuration
let _enabled = true;
let _timeoutMinutes = 10;
let _mode = 'matrix_rain'; // one of SCREENSAVER_MODES
let _requireLock = false;
let _speed = SPEEDS.normal; // how fast the drawing moves, 0.25 to 3
let _amount = AMOUNTS.normal; // how much of it there is (stars, bubbles, lights), 0.25 to 2

export function getScreensaverSettings() {
  return {
    enabled: _enabled,
    timeoutMinutes: _timeoutMinutes,
    mode: _mode,
    requireLock: _requireLock,
    speed: _speed,
    amount: _amount,
    isActive: _isActive,
  };
}

export function applyScreensaverSettings(enabled, timeoutMinutes, mode, requireLock, persist = true) {
  _enabled = enabled !== undefined ? !!enabled : _enabled;
  _timeoutMinutes = timeoutMinutes !== undefined ? parseInt(timeoutMinutes, 10) : _timeoutMinutes;
  if (mode) _mode = mode;
  _requireLock = requireLock !== undefined ? !!requireLock : _requireLock;

  if (persist) {
    try {
      localStorage.setItem('kiboto_screensaver_enabled', String(_enabled));
      localStorage.setItem('kiboto_screensaver_timeout', String(_timeoutMinutes));
      localStorage.setItem('kiboto_screensaver_mode', _mode);
      localStorage.setItem('kiboto_screensaver_require_lock', String(_requireLock));
    } catch (e) {}
    KibotoEventBus.emit('desktop-prefs:changed'); // kept with the account too
  }
}

const _within = (v, r) => Math.min(r.max, Math.max(r.min, v));

/** The screen saver's speed and amount, kept in this browser like its other settings. */
export function applyScreensaverMotion(speed, amount, persist = true) {
  if (speed !== undefined && Number.isFinite(+speed)) _speed = _within(+speed, SPEEDS);
  if (amount !== undefined && Number.isFinite(+amount)) _amount = _within(+amount, AMOUNTS);
  if (persist) {
    try {
      localStorage.setItem('kiboto_screensaver_speed', String(_speed));
      localStorage.setItem('kiboto_screensaver_amount', String(_amount));
    } catch (e) {}
    KibotoEventBus.emit('desktop-prefs:changed');
  }
}

/** The screen saver's settings as this browser's storage says (the person's own once signed in). */
function loadSavedScreensaver() {
  try {
    const sEnabled = localStorage.getItem('kiboto_screensaver_enabled');
    if (sEnabled !== null) _enabled = sEnabled === 'true';

    const sTimeout = localStorage.getItem('kiboto_screensaver_timeout');
    if (sTimeout !== null) {
      const parsed = parseInt(sTimeout, 10);
      if (!isNaN(parsed) && parsed >= 0) _timeoutMinutes = parsed;
    }

    const sMode = localStorage.getItem('kiboto_screensaver_mode');
    if (sMode && SCREENSAVER_MODES.includes(sMode)) {
      _mode = sMode;
    }

    const sLock = localStorage.getItem('kiboto_screensaver_require_lock');
    if (sLock !== null) _requireLock = sLock === 'true';
    applyScreensaverMotion(
      localStorage.getItem('kiboto_screensaver_speed') ?? undefined,
      localStorage.getItem('kiboto_screensaver_amount') ?? undefined,
      false
    );
  } catch (e) {}
}

// the person's screen saver from their account, read after the screen saver started
KibotoEventBus.on?.('desktop-prefs:applied', (d) => {
  if (_screensaverInitialized && (d?.keys || []).some((k) => k.startsWith('kiboto_screensaver_')))
    loadSavedScreensaver();
});

export function initScreensaverSystem() {
  if (_screensaverInitialized || isLcdMode()) return;
  _screensaverInitialized = true;
  loadSavedScreensaver();

  // Idle Activity listeners
  const recordActivity = () => {
    _lastActivityTime = Date.now();
    if (_isActive) {
      deactivateScreensaver();
    }
  };

  window.addEventListener('pointermove', recordActivity, { passive: true });
  window.addEventListener('pointerdown', recordActivity, { passive: true });
  window.addEventListener('keydown', recordActivity, { passive: true });
  window.addEventListener('touchstart', recordActivity, { passive: true });
  window.addEventListener('wheel', recordActivity, { passive: true });

  // Heartbeat idle check every 3 seconds
  setInterval(() => {
    if (!_enabled || _timeoutMinutes <= 0 || _isActive) return;

    // Do not engage screensaver if desktop is already locked or initial setup overlay is open
    if (
      document.documentElement.classList.contains('is-desktop-locked') ||
      document.documentElement.classList.contains('auth-required')
    ) {
      return;
    }

    const idleMs = Date.now() - _lastActivityTime;
    const thresholdMs = _timeoutMinutes * 60 * 1000;
    if (idleMs >= thresholdMs) {
      activateScreensaver(false);
    }
  }, 3000);

  // Its settings controls are in Mission Control, inserted when first needed (FE-04)
  onManagementDom(initScreensaverSettingsControls);
}

export function activateScreensaver(isPreview = false) {
  if (isLcdMode()) return;
  const container = document.getElementById('desktop-screensaver');
  if (!container) return;

  _isActive = true;
  _isPreview = isPreview;

  container.style.display = 'block';
  // Force reflow for CSS opacity transition
  void container.offsetWidth;
  container.classList.add('active');
  container.setAttribute('aria-hidden', 'false');

  const canvas = document.getElementById('screensaver-canvas');
  const clockEl = document.getElementById('screensaver-clock-display');
  // UX-19: with reduced motion asked for, the moving screensavers show the still clock instead
  const mode = prefersReducedMotion() ? 'retro_clock' : _mode;

  if (mode === 'retro_clock') {
    if (canvas) canvas.style.display = 'none';
    if (clockEl) {
      clockEl.style.display = 'block';
      startRetroClock(clockEl);
    }
  } else {
    if (clockEl) clockEl.style.display = 'none';
    if (canvas) {
      canvas.style.display = 'block';
      canvas.style.width = '100%';
      canvas.style.height = '100%';
      if (_stopArt) _stopArt();
      _stopArt = runArt(canvas, mode, { onFrame: () => _isActive, speed: _speed, amount: _amount });
    }
  }
}

export function deactivateScreensaver() {
  if (!_isActive) return;
  _isActive = false;

  const container = document.getElementById('desktop-screensaver');
  if (container) {
    container.classList.remove('active');
    setTimeout(() => {
      if (!_isActive) {
        container.style.display = 'none';
        container.setAttribute('aria-hidden', 'true');
      }
    }, 400);
  }

  // Stop animations and timers
  if (_stopArt) {
    _stopArt();
    _stopArt = null;
  }
  if (_clockInterval) {
    clearInterval(_clockInterval);
    _clockInterval = null;
  }
  if (_driftInterval) {
    clearInterval(_driftInterval);
    _driftInterval = null;
  }

  // Handle requireLock security option
  if (_requireLock && !_isPreview) {
    if (typeof window.lockDesktopScreen === 'function') {
      window.lockDesktopScreen();
    } else {
      document.documentElement.classList.add('is-desktop-locked');
    }
  }
}

// -------------------------------------------------------------
// 2. Retro Nixie / Digital Clock Engine with OLED Anti-Burn-In Drift
// -------------------------------------------------------------
function startRetroClock(clockEl) {
  const timeEl = document.getElementById('screensaver-time');
  const dateEl = document.getElementById('screensaver-date');

  const update = () => {
    const d = new Date();
    if (timeEl) {
      timeEl.textContent = formatTime(d, { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
    }
    if (dateEl) {
      dateEl.textContent = formatDate(d, { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' });
    }
  };

  update();
  _clockInterval = setInterval(update, 1000);

  // Gentle compositor-only transform drift every 45 seconds to prevent pixel burn-in on OLED displays
  const driftOffsets = [
    { x: '-2vw', y: '-5vh' },
    { x: '2vw', y: '5vh' },
    { x: '-4vw', y: '2vh' },
    { x: '4vw', y: '-2vh' },
    { x: '0vw', y: '0vh' },
  ];
  let driftIdx = 0;

  _driftInterval = setInterval(() => {
    driftIdx = (driftIdx + 1) % driftOffsets.length;
    const target = driftOffsets[driftIdx];
    clockEl.style.transform = `translate3d(calc(-50% + ${target.x}), calc(-50% + ${target.y}), 0)`;
  }, 45000);
}

// -------------------------------------------------------------
// 4. Mission Control Settings UI Binding
// -------------------------------------------------------------
export function initScreensaverSettingsControls() {
  if (_screensaverControlsBound) return;

  const enableToggle = /** @type {HTMLInputElement} */ (document.getElementById('screensaver-enable-toggle'));
  const timeoutSelect = /** @type {HTMLSelectElement} */ (document.getElementById('screensaver-timeout-select'));
  const lockToggle = /** @type {HTMLInputElement} */ (document.getElementById('screensaver-lock-toggle'));
  const previewBtn = document.getElementById('screensaver-preview-btn');
  const resetBtn = document.getElementById('screensaver-reset-btn');
  const styleCards = document.querySelectorAll('.screensaver-style-card');

  if (!enableToggle && !previewBtn && !styleCards.length) return;
  _screensaverControlsBound = true;

  // Sync state to UI elements
  if (enableToggle) {
    enableToggle.checked = _enabled;
    enableToggle.addEventListener('change', (e) => {
      applyScreensaverSettings(
        /** @type {HTMLInputElement} */ (e.target).checked,
        undefined,
        undefined,
        undefined,
        true
      );
    });
  }

  if (timeoutSelect) {
    timeoutSelect.value = String(_timeoutMinutes);
    timeoutSelect.addEventListener('change', (e) => {
      applyScreensaverSettings(undefined, /** @type {HTMLInputElement} */ (e.target).value, undefined, undefined, true);
    });
  }

  if (lockToggle) {
    lockToggle.checked = _requireLock;
    lockToggle.addEventListener('change', (e) => {
      applyScreensaverSettings(
        undefined,
        undefined,
        undefined,
        /** @type {HTMLInputElement} */ (e.target).checked,
        true
      );
    });
  }

  // Style cards selection
  styleCards.forEach((card) => {
    const cardMode = card.getAttribute('data-mode');
    if (cardMode === _mode) {
      card.classList.add('active');
      card.setAttribute('aria-checked', 'true');
    } else {
      card.classList.remove('active');
      card.setAttribute('aria-checked', 'false');
    }

    card.addEventListener('click', () => {
      styleCards.forEach((c) => {
        c.classList.remove('active');
        c.setAttribute('aria-checked', 'false');
      });
      card.classList.add('active');
      card.setAttribute('aria-checked', 'true');
      applyScreensaverSettings(undefined, undefined, cardMode, undefined, true);
    });
  });

  startPreviews(styleCards);
  bindMotionControls();

  if (previewBtn) {
    previewBtn.addEventListener('click', () => {
      activateScreensaver(true);
    });
  }

  if (resetBtn) {
    resetBtn.addEventListener('click', () =>
      showDangerConfirm(
        t('mgmt.screensaver_reset_title', 'Reset the screen saver?'),
        t(
          'mgmt.screensaver_reset_msg',
          "The screen saver goes back to Kiboto's defaults: on after 10 minutes, the falling letters, normal speed, and no sign-in when it ends."
        ),
        () => {
          applyScreensaverSettings(true, 10, 'matrix_rain', false, true);
          applyScreensaverMotion(SPEEDS.normal, AMOUNTS.normal);
          for (const id of ['screensaver-speed', 'screensaver-amount']) {
            const input = /** @type {HTMLInputElement | null} */ (document.getElementById(id));
            if (input) input.value = '1';
          }
          _restartPreviews();
          if (enableToggle) enableToggle.checked = true;
          if (timeoutSelect) timeoutSelect.value = '10';
          if (lockToggle) lockToggle.checked = false;
          styleCards.forEach((c) => {
            const isMatrix = c.getAttribute('data-mode') === 'matrix_rain';
            c.classList.toggle('active', isMatrix);
            c.setAttribute('aria-checked', isMatrix ? 'true' : 'false');
          });
          showToast(
            t('toast.screensaver_settings_restored_to_defaults', 'Screensaver settings restored to defaults'),
            'success'
          );
        },
        null,
        { okText: t('settings.reset_ok', 'Reset') }
      )
    );
  }
}

/**
 * A small moving picture of each style on its card. They run only while the cards are on screen
 * (and stop when the page is left); with reduced motion each shows one still frame.
 */
const _previewStops = new Map();
let _restartPreviews = () => {};

export function startPreviews(cards) {
  const list = Array.from(cards || []);
  if (!list.length) return;
  const still = prefersReducedMotion();
  const start = (card) => {
    const mode = card.getAttribute('data-mode');
    if (!mode || !RENDERERS[mode] || _previewStops.has(card)) return;
    let canvas = /** @type {HTMLCanvasElement | null} */ (card.querySelector('canvas.ss-preview'));
    if (!canvas) {
      canvas = document.createElement('canvas');
      canvas.className = 'ss-preview';
      canvas.setAttribute('aria-hidden', 'true');
      card.prepend(canvas);
    }
    const stop = runArt(canvas, mode, {
      fps: 20,
      still,
      onFrame: () => card.isConnected && !_isActive,
      speed: _speed,
      amount: _amount,
    });
    _previewStops.set(card, stop);
  };
  const halt = (card) => {
    _previewStops.get(card)?.();
    _previewStops.delete(card);
  };
  _restartPreviews = () => {
    for (const card of [..._previewStops.keys()]) {
      halt(card);
      start(card);
    }
  };
  if (typeof IntersectionObserver === 'undefined') {
    list.forEach(start);
    return;
  }
  const seen = new IntersectionObserver((entries) => {
    for (const e of entries) {
      const card = /** @type {HTMLElement} */ (e.target);
      if (e.isIntersecting) start(card);
      else halt(card);
    }
  });
  list.forEach((card) => seen.observe(card));
}

/** The Speed and Amount sliders under the styles: the previews follow them at once. */
function bindMotionControls() {
  /** @type {[string, string, number][]} */
  const sliders = [
    ['screensaver-speed', 'speed', _speed],
    ['screensaver-amount', 'amount', _amount],
  ];
  for (const [id, key, value] of sliders) {
    const input = /** @type {HTMLInputElement | null} */ (document.getElementById(id));
    if (!input) continue;
    input.value = String(value);
    input.addEventListener('input', () => {
      if (key === 'speed') applyScreensaverMotion(input.value, undefined);
      else applyScreensaverMotion(undefined, input.value);
      _restartPreviews();
    });
  }
}

// Expose globals for window testing & cross-module integration
if (typeof window !== 'undefined') {
  window.initScreensaverSystem = initScreensaverSystem;
  window.activateScreensaver = activateScreensaver;
  window.deactivateScreensaver = deactivateScreensaver;
  window.getScreensaverSettings = getScreensaverSettings;
  window.applyScreensaverSettings = applyScreensaverSettings;
  window.applyScreensaverMotion = applyScreensaverMotion;
  window.initScreensaverSettingsControls = initScreensaverSettingsControls;
}
