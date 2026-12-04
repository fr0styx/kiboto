/**
 * Slideshow: the next photo every few seconds, in folder order or shuffled, full screen. The bar
 * (pause, pace, shuffle, stop) shows when the pointer moves and hides again. P starts and stops.
 */
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { IV_ICONS } from './icons.js';

export const PACES = [3, 5, 10, 20];
const PREF = 'kiboto_slideshow'; // gitleaks:allow (a storage key name)

function loadPrefs() {
  try {
    const p = JSON.parse(localStorage.getItem(PREF) || '{}');
    return { pace: PACES.includes(p.pace) ? p.pace : 5, shuffle: Boolean(p.shuffle) };
  } catch (_) {
    return { pace: 5, shuffle: false };
  }
}
function savePrefs(/** @type {{pace: number, shuffle: boolean}} */ p) {
  try {
    localStorage.setItem(PREF, JSON.stringify(p));
  } catch (_) {
    // private mode: the choice lasts this visit
  }
}

/**
 * A shuffled order that starts after the current photo and visits every other photo once.
 * @param {number} count @param {number} current @param {() => number} [rand]
 */
export function shuffledOrder(count, current, rand = Math.random) {
  const rest = [];
  for (let i = 0; i < count; i++) if (i !== current) rest.push(i);
  for (let i = rest.length - 1; i > 0; i--) {
    const j = Math.floor(rand() * (i + 1));
    [rest[i], rest[j]] = [rest[j], rest[i]];
  }
  return rest;
}

/** The slideshow bar. @param {boolean} paused @param {{pace: number, shuffle: boolean}} prefs */
function barHtml(paused, prefs) {
  return `
      <button type="button" class="iv-show-btn" data-show="pause" aria-label="${escapeHtml(paused ? t('iv.show_resume', 'Resume') : t('iv.show_pause', 'Pause'))}" title="${escapeHtml(paused ? t('iv.show_resume', 'Resume') : t('iv.show_pause', 'Pause'))}">${paused ? IV_ICONS.play : IV_ICONS.pause}</button>
      <label class="iv-show-pace"><span class="sr-only">${escapeHtml(t('iv.show_pace', 'Time per photo'))}</span>
        <select data-show="pace">${PACES.map((s) => `<option value="${s}"${s === prefs.pace ? ' selected' : ''}>${escapeHtml(t('iv.show_seconds', '{n} s', { n: s }))}</option>`).join('')}</select>
      </label>
      <button type="button" class="iv-show-btn" data-show="shuffle" aria-pressed="${prefs.shuffle}" aria-label="${escapeHtml(t('iv.show_shuffle', 'Shuffle'))}" data-i18n-aria-label="iv.show_shuffle" title="${escapeHtml(t('iv.show_shuffle', 'Shuffle'))}" data-i18n-title="iv.show_shuffle">${IV_ICONS.shuffle}</button>
      <button type="button" class="iv-show-btn" data-show="stop" aria-label="${escapeHtml(t('iv.show_stop', 'End slideshow (P)'))}" data-i18n-aria-label="iv.show_stop" title="${escapeHtml(t('iv.show_stop', 'End slideshow (P)'))}" data-i18n-title="iv.show_stop">${IV_ICONS.stop}</button>`;
}

/**
 * @param {{stage: HTMLElement, count: () => number, index: () => number, show: (i: number) => void,
 *   onChange: (running: boolean) => void}} host
 */
export function createSlideshow(host) {
  const prefs = loadPrefs();
  let timer = /** @type {any} */ (0);
  let hideTimer = /** @type {any} */ (0);
  let paused = false;
  let running = false;
  /** @type {number[]} */
  let order = [];
  /** @type {HTMLElement|null} */
  let bar = null;

  const tick = () => {
    clearTimeout(timer);
    if (!running || paused) return;
    timer = setTimeout(() => {
      if (typeof document !== 'undefined' && document.hidden) return tick(); // wait while the tab is hidden
      const n = host.count();
      if (n < 2) return stop();
      let next;
      if (prefs.shuffle) {
        if (!order.length) order = shuffledOrder(n, host.index());
        next = /** @type {number} */ (order.shift());
      } else next = (host.index() + 1) % n;
      host.show(next);
      tick();
    }, prefs.pace * 1000);
  };

  const drawBar = () => {
    if (!bar) return;
    bar.innerHTML = barHtml(paused, prefs);
  };

  const wake = () => {
    if (!bar) return;
    bar.classList.remove('is-idle');
    host.stage.classList.remove('iv-idle');
    clearTimeout(hideTimer);
    hideTimer = setTimeout(() => {
      if (bar && !bar.contains(document.activeElement)) {
        bar.classList.add('is-idle');
        host.stage.classList.add('iv-idle');
      }
    }, 2500);
  };

  const onBar = (/** @type {Event} */ e) => {
    const el = /** @type {HTMLElement|null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-show]'));
    if (!el) return;
    const what = el.dataset.show;
    if (e.type === 'change' && what === 'pace') {
      prefs.pace = Number(/** @type {HTMLSelectElement} */ (el).value) || 5;
      savePrefs(prefs);
      tick();
      return;
    }
    if (e.type !== 'click') return;
    e.stopPropagation();
    if (what === 'pause') togglePause();
    else if (what === 'shuffle') {
      prefs.shuffle = !prefs.shuffle;
      order = [];
      savePrefs(prefs);
      drawBar();
    } else if (what === 'stop') stop();
  };

  function start() {
    if (running || host.count() < 2) return false;
    running = true;
    paused = false;
    order = [];
    bar = document.createElement('div');
    bar.className = 'iv-show-bar';
    bar.setAttribute('role', 'group');
    bar.setAttribute('aria-label', t('iv.slideshow', 'Slideshow'));
    host.stage.appendChild(bar);
    drawBar();
    bar.addEventListener('click', onBar);
    bar.addEventListener('change', onBar);
    host.stage.addEventListener('pointermove', wake);
    host.stage.classList.add('iv-showing');
    wake();
    host.onChange(true);
    tick();
    return true;
  }

  function stop() {
    if (!running) return;
    running = false;
    clearTimeout(timer);
    clearTimeout(hideTimer);
    host.stage.removeEventListener('pointermove', wake);
    host.stage.classList.remove('iv-showing', 'iv-idle');
    bar?.remove();
    bar = null;
    host.onChange(false);
  }

  function togglePause() {
    paused = !paused;
    drawBar();
    tick();
  }

  return {
    start,
    stop,
    togglePause,
    toggle: () => (running ? (stop(), false) : start()),
    get running() {
      return running;
    },
    /** A photo was picked by hand: count the time from now. */
    restartTimer: () => tick(),
  };
}
