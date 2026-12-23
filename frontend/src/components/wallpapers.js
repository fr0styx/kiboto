import { loadWithSection, onManagementDom } from '../management-dom.js';
import { state } from '../state.js';
/**
 * Kiboto wallpaper: the active wallpaper and the readability and glass settings, which
 * the desktop needs from the first paint. The gallery, upload, rename, delete and the sliders are
 * in wallpaper-pane.js, loaded when Mission Control's pane opens or an image is dropped (NUX-15).
 */
import { api } from '../api.js';
import { signedUrl } from '../signed-url.js';
import { KibotoEventBus } from '../event-bus.js';
// Kept decoupled from wallpaper-presets.js so the preset catalog stays in the lazy Settings chunk.
const PRESET_ID_RE = /^(?:gradient|scenic|neon|black|live)-[a-z0-9-]+$/;
const LIVE_URL_RE = /^\/wallpapers\/(live-[a-z0-9-]+)\.(?:webp|svg)$/;
let _liveMod = null;
const _liveGen = new WeakMap();
import { isPhone } from '../device.js';
import { rememberCurrentWallpaper, rememberWallpaperFor, sanitizePublicWallpaperChoice } from '../look.js';

let _loadPromise = null;
let _currentFiles = [];
let _view = null; // the last answer of GET /api/wallpapers

/** The person's own wallpaper, one of their desktop settings (account-desktop-prefs.js): absent is
 *  the household default, 'none' the theme gradient, 'shared:NAME' or 'mine:NAME' a picture. */
export const CHOICE_KEY = 'kiboto_wallpaper_choice'; // gitleaks:allow (a storage key name)
export const LOGIN_BG_KEY = 'kiboto_login_wallpaper'; // gitleaks:allow (a storage key name)

/** Resolves a public-safe wallpaper choice ('none', 'preset:id', 'shared:name', or legacy /wallpapers/ URL) to a URL or 'none'. */
export function resolvePublicWallpaperUrl(raw, activeUrl = '') {
  const clean = sanitizePublicWallpaperChoice(raw);
  if (!clean) return '';
  if (clean === 'none') return 'none';
  if (clean.startsWith('preset:')) {
    const id = clean.slice(7);
    const photo = /^(?:live-|scenic-|black-(?:eclipse|starfield)$|neon-tokyo-dusk$)/.test(id);
    return `/wallpapers/${id}.${photo ? 'webp' : 'svg'}`;
  }
  if (clean.startsWith('shared:')) {
    const encoded = encodeURIComponent(clean.slice(7));
    const base = `/api/wallpapers/download/${encoded}`;
    if (typeof activeUrl === 'string' && (activeUrl === base || activeUrl.startsWith(`${base}?`))) {
      return activeUrl;
    }
    return base;
  }
  return '';
}

/** Returns the live wallpaper scene id when url points to a bundled live photo or legacy SVG, else ''. */
export const liveWallpaperId = (url) => (typeof url === 'string' && LIVE_URL_RE.exec(url)?.[1]) || '';

function isLiveSuppressed() {
  const cls = typeof document !== 'undefined' ? document.body?.classList : null;
  return Boolean(
    isPhone() ||
    state.isLcdDirect ||
    cls?.contains('phone-shell') ||
    cls?.contains('lcd-direct') ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=lcd'))
  );
}

/** Mounts or unmounts the lazy animated wallpaper layer inside #desktop-wallpaper or #dt-wallpaper. */
export function syncLiveLayer(el, url, preview = false) {
  if (!el) return;
  const gen = (_liveGen.get(el) || 0) + 1;
  _liveGen.set(el, gen);
  const srcUrl = url === undefined ? el.style.backgroundImage?.match(/url\(["']?([^"')]+)["']?\)/)?.[1] : url;
  const id = liveWallpaperId(srcUrl);
  if (id && !isLiveSuppressed()) {
    import('./wallpaper-live.js')
      .then((m) => {
        _liveMod = m;
        if (gen !== _liveGen.get(el) || isLiveSuppressed()) return;
        m.mountLiveWallpaper(el, id, { preview });
      })
      .catch(() => {});
  } else if (_liveMod) {
    _liveMod.unmountLiveWallpaper(el);
  } else {
    el.querySelector('.kb-live-wp')?.remove();
  }
}

export function storeChoice(choice) {
  try {
    if (choice) localStorage.setItem(CHOICE_KEY, choice);
    else localStorage.removeItem(CHOICE_KEY);
  } catch {
    /* storage blocked */
  }
  rememberCurrentWallpaper({ wp: choice || '' });
  KibotoEventBus.emit('desktop-prefs:changed'); // kept with the account, on every browser
}

export function readChoice() {
  try {
    return localStorage.getItem(CHOICE_KEY) || '';
  } catch {
    return '';
  }
}

/**
 * The picture a choice shows: { url, name, own }, or null for the theme gradient. A picture that is
 * gone, or no choice at all, is the household default (the admin's choice for everyone).
 * @param {string} choice
 * @param {{files?: string[], mine?: string[], household?: string|null, active?: string|null, version?: number|null, mine_version?: number|null, versions?: Record<string, number|null>, mine_versions?: Record<string, number|null>}} view
 */
export function resolveWallpaper(choice, view) {
  const v = view || {};
  // each picture's one address: its name and its own version (the server keeps it cached for good)
  const at = (route, name, version) =>
    `/api/wallpapers/${route}/${encodeURIComponent(name)}${version ? `?v=${version}` : ''}`;
  const shared = (name) => ({ url: at('download', name, v.versions?.[name] ?? v.version), name, own: false });
  const preset = (id) => {
    if (!PRESET_ID_RE.test(id || '')) return null;
    const photo = /^(?:live-|scenic-|black-(?:eclipse|starfield)$|neon-tokyo-dusk$)/.test(id);
    return { url: '/wallpapers/' + id + (photo ? '.webp' : '.svg'), name: id, own: false, preset: true };
  };
  if (choice === 'none') return null;
  const colon = (choice || '').indexOf(':');
  const kind = colon > 0 ? choice.slice(0, colon) : '';
  const name = colon > 0 ? choice.slice(colon + 1) : '';
  if (kind === 'preset') {
    const hit = preset(name);
    if (hit) return hit;
  }
  if (kind === 'shared' && (v.files || []).includes(name)) return shared(name);
  if (kind === 'mine' && (v.mine || []).includes(name))
    return { url: at('mine', name, v.mine_versions?.[name] ?? v.mine_version), name, own: true };
  const household = v.household !== undefined ? v.household : v.active;
  if (!household) return null;
  if (String(household).startsWith('preset:')) return preset(String(household).slice(7));
  return shared(household);
}

/** Shows the picture the person's choice says (with the list last read from the server). */
export function applyWallpaperChoice(view = _view, opts = {}) {
  const pic = resolveWallpaper(readChoice(), view || {});
  if (pic) setWallpaper(pic.url, pic.own || pic.preset ? null : pic.name, opts);
  else setWallpaper(null, null, opts);
}

let _shown = ''; // the address on the screen
let _turn = 0;

/**
 * Shows a picture once the browser has it whole: the one on screen stays until then, and the same
 * address again changes nothing. Everyone's pictures keep one plain address (public, cached for good);
 * the person's own are signed with the page key (ADR 0025).
 */
export function setWallpaper(picture, filename = null, opts = {}) {
  if (isPhone() && !opts?.force) return;
  const url =
    picture?.startsWith('/api/wallpapers/download/') || picture?.startsWith('/wallpapers/')
      ? picture
      : signedUrl(picture);
  if (
    state.isLcdDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=lcd')) ||
    (document.body && document.body.classList.contains('lcd-direct'))
  )
    return;
  const turn = ++_turn;
  const early = document.getElementById('kiboto-wallpaper-early-style');
  const img = url && url !== (_shown || (early && localStorage.getItem('kiboto_active_wallpaper_url'))) && new Image();
  if (!img || !img.decode) return showWallpaper(url, filename);
  img.src = url;
  img
    .decode()
    .then(() =>
      import('./wallpaper-colour.js').then((m) => {
        if (turn === _turn) m.keepColour(img);
      })
    )
    .catch(() => {})
    .then(() => turn === _turn && showWallpaper(url, filename));
}

function showWallpaper(url, filename) {
  _shown = url || '';
  const wpLayer = typeof document !== 'undefined' ? document.getElementById('desktop-wallpaper') : null;

  if (url) {
    try {
      // the page's first script shows this before anything loads (index.html)
      localStorage.setItem('kiboto_active_wallpaper_url', url);
      if (filename) localStorage.setItem('kiboto_active_wallpaper', filename);
      else localStorage.removeItem('kiboto_active_wallpaper');
    } catch (e) {}
    if (wpLayer) {
      wpLayer.style.setProperty('background-image', `url('${url}')`);
      wpLayer.style.display = 'block';
    }
    const dtWp = typeof document !== 'undefined' ? document.getElementById('dt-wallpaper') : null;
    if (dtWp) {
      dtWp.style.setProperty('background-image', `url('${url}')`);
      dtWp.style.display = 'block';
    }
    document.body.style.setProperty('background-image', `url('${url}')`, 'important');
    document.body.style.setProperty('background-size', 'cover', 'important');
    document.body.style.setProperty('background-position', 'center center', 'important');
    document.body.style.setProperty('background-repeat', 'no-repeat', 'important');
    document.body.style.setProperty('background-attachment', 'fixed', 'important');
  } else {
    try {
      localStorage.removeItem('kiboto_active_wallpaper');
      localStorage.removeItem('kiboto_active_wallpaper_url');
      localStorage.removeItem('kiboto_wallpaper_colour');
    } catch (e) {}
    document.documentElement.style.removeProperty('--wallpaper-colour');
    if (wpLayer) {
      wpLayer.style.removeProperty('background-image');
      wpLayer.style.display = 'none';
    }
    const dtWp = typeof document !== 'undefined' ? document.getElementById('dt-wallpaper') : null;
    if (dtWp) {
      dtWp.style.removeProperty('background-image');
    }
    document.body.style.removeProperty('background-image');
    document.body.style.removeProperty('background-size');
    document.body.style.removeProperty('background-position');
    document.body.style.removeProperty('background-repeat');
    document.body.style.removeProperty('background-attachment');
  }

  const earlyWp = document.getElementById('kiboto-wallpaper-early-style');
  if (earlyWp && earlyWp.parentNode) {
    earlyWp.parentNode.removeChild(earlyWp);
  }
  syncLiveLayer(wpLayer, url);
  syncLiveLayer(typeof document !== 'undefined' ? document.getElementById('dt-wallpaper') : null, url, true);
  // "Match my wallpaper" (APP-D) and the gallery's marked card (wallpaper-pane.js) listen
  KibotoEventBus.emit?.('wallpaper:set', { url });
}

export function loadWallpapers(opts = {}) {
  if (isPhone() && !opts?.force) return Promise.resolve(null);
  if (_loadPromise) return _loadPromise;
  const owner = _wallpaperOwner;
  _loadPromise = (async () => {
    try {
      const data = (await api.get('/api/wallpapers')) || {};
      if (owner !== _wallpaperOwner) return;
      _view = data;
      _currentFiles = data.files || [];
      // the gallery and the list are Mission Control's: drawn only once that pane is there (NUX-15)
      if (document.getElementById('wallpaper-gallery-grid') || document.getElementById('wallpaper-select')) {
        const pane = await import('./wallpaper-pane.js');
        if (owner !== _wallpaperOwner) return;
        pane.showWallpaperList(_currentFiles, data.active, data.version, data);
      }
      applyWallpaperChoice(data, opts);
    } catch (err) {
      console.warn('Could not load wallpapers', err);
    }
  })().finally(() => {
    if (owner === _wallpaperOwner) _loadPromise = null;
  });
  return _loadPromise;
}

/**
 * The Solid window look (Eco) as chosen, from the first paint on. It was put back only when the
 * Appearance pane first opened, so after a refresh the windows were see-through until then. The
 * page's first script sets it on <html> (there is no <body> yet); here it moves to <body>, where the
 * Appearance pane and the theme import read and change it.
 */
export function restoreSolidLook() {
  let eco = false;
  try {
    eco = localStorage.getItem('kiboto_eco_mode') === 'true';
  } catch {}
  document.documentElement.removeAttribute('data-performance-mode');
  if (eco) document.body.setAttribute('data-performance-mode', 'eco');
  else document.body.removeAttribute('data-performance-mode');
}

/** @type {any} wallpaper-pane.js once in: the gallery is drawn with the Look page, not after it */
let _pane = null;
const loadPane = () => import('./wallpaper-pane.js').then((m) => (_pane = m));

/** The pictures' list as last loaded (the start-up load), or null before it is in. */
export function knownWallpapers() {
  return _view ? { files: _currentFiles, view: _view } : null;
}

export function initWallpapers() {
  restoreSolidLook();
  // the Look page's gallery comes with its part: the pane's code, and the list the start-up asked for
  loadWithSection('mgmt-sec-wallpaper', () => Promise.all([loadPane(), _loadPromise]));
  onManagementDom(
    () => (_pane ? _pane.initWallpaperPane() : loadPane().then((pane) => pane.initWallpaperPane())),
    'mgmt-sec-wallpaper'
  );
}

/**
 * Wallpaper Readability & Contrast Engine (Dimming & Blur)
 */
export const WALLPAPER_BLUR_MAX = 30;

/** The blur slider moves along a curve: its first half covers 0 to 7.5 px in half pixels, where each
 * step shows, and the second half the stronger blurs up to 30 px. `pos` is the slider's 0-100. */
export function blurFromPosition(pos) {
  const p = Math.max(0, Math.min(100, Number(pos) || 0)) / 100;
  return Math.round(WALLPAPER_BLUR_MAX * p * p * 2) / 2;
}

/** Where the slider sits for a blur in px (the inverse of blurFromPosition). */
export function positionFromBlur(px) {
  const b = Math.max(0, Math.min(WALLPAPER_BLUR_MAX, Number(px) || 0));
  return Math.round(Math.sqrt(b / WALLPAPER_BLUR_MAX) * 100);
}

export function applyWallpaperReadability(dimPercent, blurPx, persist = true) {
  dimPercent = Math.max(0, Math.min(70, parseInt(dimPercent, 10) || 0));
  blurPx = Math.round(Math.max(0, Math.min(WALLPAPER_BLUR_MAX, parseFloat(blurPx) || 0)) * 2) / 2;

  if (typeof document !== 'undefined') {
    if (document.documentElement) {
      document.documentElement.style.setProperty('--wallpaper-dim', (dimPercent / 100).toFixed(2));
      document.documentElement.style.setProperty('--wallpaper-blur', `${blurPx}px`);
      document.documentElement.classList.toggle('has-wallpaper-blur', blurPx > 0);
    }
    const dimVal = document.getElementById('wallpaper-dim-val');
    const dimSlider = /** @type {HTMLInputElement} */ (document.getElementById('wallpaper-dim-slider'));
    const blurVal = document.getElementById('wallpaper-blur-val');
    const blurSlider = /** @type {HTMLInputElement} */ (document.getElementById('wallpaper-blur-slider'));

    if (dimVal) dimVal.textContent = `${dimPercent}%`;
    if (dimSlider && parseInt(dimSlider.value, 10) !== dimPercent) dimSlider.value = dimPercent;
    if (blurVal) blurVal.textContent = `${blurPx} px`;
    if (blurSlider && blurFromPosition(blurSlider.value) !== blurPx)
      blurSlider.value = String(positionFromBlur(blurPx));

    if (typeof window !== 'undefined' && typeof window.syncDesktopTwinPreview === 'function') {
      window.syncDesktopTwinPreview({ wallpaperDim: dimPercent, wallpaperBlur: blurPx });
    }
  }

  if (persist) {
    try {
      localStorage.setItem('kiboto_wallpaper_dim', dimPercent.toString());
      localStorage.setItem('kiboto_wallpaper_blur', blurPx.toString());
    } catch (e) {}
    KibotoEventBus.emit('desktop-prefs:changed'); // kept with the account too
  }
}

/**
 * Glassmorphism & Visual Effects Engine (Acrylic Blur, Opacity, Radius, Specular Glow)
 */
export function applyGlassSettings(blurPx, opacityPercent, radiusPx, glowEnabled, persist = true) {
  blurPx = Math.max(0, Math.min(40, parseInt(blurPx, 10) || 0));
  opacityPercent = Math.max(30, Math.min(95, parseInt(opacityPercent, 10) || 72));
  radiusPx = ['6px', '12px', '20px'].includes(radiusPx) ? radiusPx : '12px';
  glowEnabled = Boolean(glowEnabled);

  if (typeof document !== 'undefined') {
    if (document.documentElement) {
      document.documentElement.style.setProperty('--glass-blur', `${blurPx}px`);
      document.documentElement.style.setProperty('--glass-opacity', (opacityPercent / 100).toFixed(2));
      document.documentElement.style.setProperty('--window-radius', radiusPx);
      document.documentElement.style.setProperty('--window-glow-enabled', glowEnabled ? '1' : '0');
    }
    if (document.body) {
      document.body.classList.toggle('no-specular-glow', !glowEnabled);
    }

    const blurVal = document.getElementById('glass-blur-val');
    const blurSlider = /** @type {HTMLInputElement} */ (document.getElementById('glass-blur-slider'));
    const opacityVal = document.getElementById('glass-opacity-val');
    const opacitySlider = /** @type {HTMLInputElement} */ (document.getElementById('glass-opacity-slider'));
    const glowToggle = /** @type {HTMLInputElement} */ (document.getElementById('window-glow-toggle'));
    const radiusBtns = document.querySelectorAll('.window-radius-btn');

    if (blurVal) blurVal.textContent = `${blurPx}px`;
    if (blurSlider && parseInt(blurSlider.value, 10) !== blurPx) blurSlider.value = blurPx;
    if (opacityVal) opacityVal.textContent = `${opacityPercent}%`;
    if (opacitySlider && parseInt(opacitySlider.value, 10) !== opacityPercent) opacitySlider.value = opacityPercent;
    if (glowToggle) glowToggle.checked = glowEnabled;

    radiusBtns.forEach((btn) => {
      const isMatch = btn.dataset.radius === radiusPx;
      btn.classList.toggle('active', isMatch);
      btn.setAttribute('aria-checked', isMatch ? 'true' : 'false');
    });

    if (typeof window !== 'undefined') /** @type {any} */ (window).syncWindowStyleUI?.();
    if (typeof window !== 'undefined' && typeof window.syncDesktopTwinPreview === 'function') {
      window.syncDesktopTwinPreview({
        glassBlur: blurPx,
        glassOpacity: opacityPercent,
        windowRadius: radiusPx,
        windowGlow: glowEnabled,
      });
    }
  }

  if (persist) {
    try {
      localStorage.setItem('kiboto_glass_blur', blurPx.toString());
      localStorage.setItem('kiboto_glass_opacity', opacityPercent.toString());
      localStorage.setItem('kiboto_window_radius', radiusPx);
      localStorage.setItem('kiboto_window_glow', glowEnabled ? 'true' : 'false');
    } catch (e) {}
    KibotoEventBus.emit('desktop-prefs:changed'); // kept with the account too
  }
}

function stored(key, fallback) {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : v;
  } catch {
    return fallback;
  }
}

/** The wallpaper's dimming and blur, the glass and the Solid look as this browser's storage says:
 *  the person's own once their account was read after the page drew them. */
export function applySavedLook() {
  applyWallpaperReadability(stored('kiboto_wallpaper_dim', 15), stored('kiboto_wallpaper_blur', 0), false);
  applyGlassSettings(
    stored('kiboto_glass_blur', 24),
    stored('kiboto_glass_opacity', 72),
    stored('kiboto_window_radius', '12px'),
    stored('kiboto_window_glow', 'false') === 'true',
    false
  );
  restoreSolidLook();
  _liveMod?.syncLiveWallpaperState();
}

let _wallpaperOwner = 0;
KibotoEventBus.on?.('desktop-prefs:owner-changed', () => {
  // Discard even a pending decode or list from the previous account.
  _wallpaperOwner++;
  _loadPromise = null;
  _view = null;
  _currentFiles = [];
  setWallpaper(null, null, { force: true });
  loadWallpapers({ force: Boolean(document.getElementById('wallpaper-gallery-grid')) });
});
const LOOK_KEYS = /^kiboto_(wallpaper_|glass_|window_radius|window_glow|eco_mode)/;
KibotoEventBus.on?.('session:user', (user) => {
  if (!user?.username) return;
  try {
    rememberWallpaperFor(user.username, {
      wp: localStorage.getItem(CHOICE_KEY) || '',
      loginWp: localStorage.getItem(LOGIN_BG_KEY) || '',
    });
  } catch {}
});
KibotoEventBus.on?.('desktop-prefs:applied', (d) => {
  const keys = d?.keys || [];
  if (keys.some((k) => LOOK_KEYS.test(k))) applySavedLook();
  if (keys.includes(CHOICE_KEY)) {
    rememberCurrentWallpaper({ wp: readChoice() });
    loadWallpapers(); // the person's own picture, from their account
  }
  if (keys.includes(LOGIN_BG_KEY)) {
    try {
      rememberCurrentWallpaper({ loginWp: localStorage.getItem(LOGIN_BG_KEY) || '' });
    } catch {}
  }
});
