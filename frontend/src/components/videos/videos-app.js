/**
 * Videos: the video player as an app of its own in the dock. Its home window has Home (Continue
 * watching, Next up, Recently added, My list and the family lists), Films, TV shows, Home videos and
 * Folders, a page per film and per show, search and Video settings (videos-home.js); each film plays
 * in a window of its own (several at once, each its own player from components/player/). File
 * Explorer opens videos here too, and its sidebar has a Videos entry that opens the home.
 *
 * A file player with a home, not a media library: no scraping, no .nfo files written, nothing
 * fetched from the internet. Jellyfin is the app for that.
 */
import { api } from '../../api.js';
import { setStateHooks, peekPendingAppState, applyPendingAppState } from '../dock/app-state-registry.js';
import { signedUrl, SHORT_URL_SECS } from '../../signed-url.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { formatBytes } from '../../format.js';
import { makeDraggable, bringToFront, toggleWindowMaximize } from '../dock.js';
import { pageBackByButton } from '../page-back.js';
import { createHome } from './videos-home.js';
import '../../styles/viewer-lazy.css'; // the player's look (shared with the file viewer)
import '../../styles/videos-lazy.css';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('videos');

export const HOME_ID = 'videos-window';
export const DOCK_ID = 'videos';
const ICON = '#i-video';
const TAB_NAMES = () => [
  ['home', t('vsec.home_tab', 'Home')],
  ['films', t('vsec.films', 'Films')],
  ['shows', t('vsec.shows', 'TV shows')],
  ['clips', t('vsec.home', 'Home videos')],
  ['folders', t('vsec.folders', 'Folders')],
];
const CASCADE_PX = 28;

/** @type {Map<string, {win: HTMLElement, path: string, name: string, gallery: any[], index: number, controller: any, seq: number, from?: string}>} */
const _players = new Map();
/** @type {ReturnType<typeof createHome> | null} */
let _home = null;

const dm = () => /** @type {any} */ (window).DockManager;

function controlsHtml(prefix) {
  const ctl = (act, cls, key, words) =>
    html`<button type="button" class="win-btn ${cls}" data-${prefix}="${act}" title="${t(key, words)}" data-i18n-title="${key}" aria-label="${t(key, words)}" data-i18n-aria-label="${key}"></button>`;
  return html`<div class="os-window-controls">
    ${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}${ctl('max', 'max-btn', 'ui.maximize', 'Maximize')}${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}
  </div>`;
}

function show(win, dockId, title, onClose = null) {
  const d = dm();
  if (d) {
    if (!d.windows?.[dockId]?.el) d.register(dockId, win, ICON, title);
    // the dock's own Close (its menu, its preview) closes through the window's close
    if (onClose && d.windows?.[dockId]) d.windows[dockId].onClose = onClose;
    d.restore(dockId);
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.display = 'flex';
  bringToFront(win);
}

function syncPlayerFullscreen(win, active) {
  if (!win) return;
  if (active && document.body.classList.contains('phone-shell')) {
    win.classList.add('kb-phone-fullscreen');
    document.body.classList.add('kb-phone-fs-open');
    return;
  }
  win.classList.remove('kb-phone-fullscreen');
  if (!document.querySelector('.kb-phone-fullscreen')) {
    document.body.classList.remove('kb-phone-fs-open');
  }
}

function hide(win, dockId, how) {
  if (win.classList.contains('videos-player-window')) {
    syncPlayerFullscreen(win, false);
  } else if (win.id === HOME_ID) {
    /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(HOME_ID);
  }
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister(dockId);
  else d.minimize(dockId);
}

function bindWindow(win, prefix, dockId, onClose) {
  win.querySelector(`[data-${prefix}="min"]`)?.addEventListener('click', () => hide(win, dockId, 'min'));
  win.querySelector(`[data-${prefix}="max"]`)?.addEventListener('click', () => toggleWindowMaximize(win, dockId));
  win.querySelector(`[data-${prefix}="close"]`)?.addEventListener('click', () => onClose());
  win.addEventListener('mousedown', () => bringToFront(win));
}

// ---- the home window ---------------------------------------------------------------------------

function ensureHome() {
  let win = document.getElementById(HOME_ID);
  if (win) return win;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${HOME_ID}" class="os-window videos-window" role="dialog" aria-labelledby="vapp-title" data-phone-head="1">
      <div class="os-window-header">
        <div class="os-window-title"><svg class="ic vapp-title-ic" aria-hidden="true"><use href="${ICON}"/></svg><span id="vapp-title">${t('vapp.title', 'Cinema')}</span></div>
        ${controlsHtml('vappw')}
      </div>
      <div class="vapp-top">
        <button type="button" class="btn-pill-toggle is-ghost vapp-back" data-vapp-back hidden>${t('vapp.back', 'Back')}</button>
        <h2 class="vapp-heading" aria-live="polite">${t('vapp.title', 'Cinema')}</h2>
        <nav class="vapp-tabs" data-vapp-tabs aria-label="${t('vsec.label', 'Sections')}" data-i18n-aria-label="vsec.label">
          ${TAB_NAMES().map(([tab, words]) => html`<button type="button" class="vapp-tab" data-vapp-tab="${tab}" ${tab === 'home' ? 'aria-current="page"' : ''}>${words}</button>`)}
        </nav>
        <label class="vapp-find" data-vapp-find><svg class="zi vapp-find-ic" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-search" /></svg><input type="search" class="vapp-search" placeholder="${t('vapp.search', 'Search films, shows, home videos')}" aria-label="${t('vapp.search', 'Search films, shows, home videos')}" data-i18n-placeholder="vapp.search" data-i18n-aria-label="vapp.search" enterkeyhint="search"></label>
        <button type="button" class="vapp-ibtn vapp-find-btn" data-vapp-find-open aria-expanded="false" aria-label="${t('vapp.search', 'Search films, shows, home videos')}" data-i18n-aria-label="vapp.search" title="${t('vapp.search', 'Search films, shows, home videos')}" data-i18n-title="vapp.search"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-search" /></svg></button>
        <span class="vapp-top-status" data-vapp-top-status></span>
        <button type="button" class="vapp-ibtn vapp-set-btn" data-vapp-settings aria-pressed="false" aria-label="${t('vset.title', 'Cinema settings')}" data-i18n-aria-label="vset.title" title="${t('vset.title', 'Cinema settings')}" data-i18n-title="vset.title"><svg class="zi vapp-set-ic" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-settings" /></svg></button>
      </div>
      <div class="vapp-body" data-vapp-body aria-busy="true" tabindex="-1"></div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(HOME_ID));
  bindWindow(win, 'vappw', DOCK_ID, closeHome);
  makeDraggable(win, win.querySelector('.os-window-header'), DOCK_ID);
  // the phone's own Back: show/movie detail or settings go back one step before closing Cinema
  pageBackByButton(win, '[data-vapp-back], [data-vset-back]', () => {
    if (_home && (_home.trail.length > 0 || _home.view === 'settings')) {
      _home.back();
      return true;
    }
    return false;
  });
  _home = createHome({
    body: /** @type {HTMLElement} */ (win.querySelector('[data-vapp-body]')),
    heading: /** @type {HTMLElement} */ (win.querySelector('.vapp-heading')),
    back: /** @type {HTMLElement} */ (win.querySelector('[data-vapp-back]')),
    search: /** @type {HTMLInputElement} */ (win.querySelector('.vapp-search')),
    find: /** @type {HTMLElement} */ (win.querySelector('[data-vapp-find]')),
    findOpen: /** @type {HTMLElement} */ (win.querySelector('[data-vapp-find-open]')),
    status: /** @type {HTMLElement} */ (win.querySelector('[data-vapp-top-status]')),
    tabs: /** @type {HTMLElement} */ (win.querySelector('[data-vapp-tabs]')),
    settings: /** @type {HTMLElement} */ (win.querySelector('[data-vapp-settings]')),
    root: win,
    open: (path, name, gallery, opts = {}) => openVideo(path, name, { ...opts, gallery }),
    files: (path) => openInFiles(path),
    download: (path, name) => download(path, name),
  });
  return win;
}

function closeHome() {
  const win = document.getElementById(HOME_ID);
  _home?.destroy();
  _home = null;
  if (win) {
    hide(win, DOCK_ID, 'close');
    win.remove();
  }
}

function openInFiles(path) {
  const w = /** @type {any} */ (window);
  if (typeof w.openFileManager === 'function') w.openFileManager(path || null);
  else document.getElementById('fm-desktop-icon')?.click();
}

/** Opens the Videos home (or brings it forward) and reads what is new; `settings`: at its Settings
 *  (from Settings' search and Start's). */
export function openVideosApp(/** @type {{settings?: boolean}} */ opts = {}) {
  const alreadyOpen = Boolean(document.getElementById(HOME_ID));
  const win = ensureHome();
  show(win, DOCK_ID, t('vapp.title', 'Cinema'), closeHome);
  if (opts.settings) _home?.settings();
  else if (peekPendingAppState(DOCK_ID)) applyPendingAppState(DOCK_ID);
  else if (!alreadyOpen || !_home?.hasContent || _home?.view === 'home') _home?.home();
  else _home?.syncPhoneHeader?.();
  return win;
}

// ---- player windows ----------------------------------------------------------------------------

function freeNumber() {
  let n = 2;
  while (_players.has(`${DOCK_ID}-${n}`)) n++;
  return n;
}

function closePlayer(dockId) {
  const p = _players.get(dockId);
  if (!p) return;
  _players.delete(dockId);
  p.seq++;
  try {
    p.controller?.destroy();
  } catch (err) {
    console.warn('Player cleanup failed:', err);
  }
  hide(p.win, dockId, 'close');
  p.win.remove();
  syncPlayerFullscreen(p.win, false);
  const homeWin = document.getElementById(HOME_ID);
  if (!_players.size && homeWin?.classList.contains('open')) {
    _home?.syncPhoneHeader?.();
  }
}

function playerWindow(dockId, n, name) {
  const id = `videos-player-${n}`;
  document.getElementById(id)?.remove();
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${id}" class="os-window videos-window videos-player-window" role="dialog" aria-labelledby="${id}-title" data-window-id="${dockId}">
      <div class="os-window-header">
        <div class="os-window-title"><svg class="ic vapp-title-ic" aria-hidden="true"><use href="${ICON}"/></svg><span id="${id}-title" class="vapp-film-title os-window-title-text" title="${name}">${name}</span><span class="vapp-meta os-window-title-meta" data-vapp-meta></span></div>
        ${controlsHtml('vappp')}
      </div>
      <button type="button" class="vapp-player-fs-close" data-vapp-fs-close title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-x" /></svg></button>
      <div class="quicklook-body vapp-stage" data-vapp-stage></div>
    </div>`
  );
  const win = /** @type {HTMLElement} */ (document.getElementById(id));
  bindWindow(win, 'vappp', dockId, () => closePlayer(dockId));
  win.querySelector('[data-vapp-fs-close]')?.addEventListener('click', () => closePlayer(dockId));
  /** @type {any} */ (win).pageBack = () => {
    closePlayer(dockId);
    return true;
  };
  makeDraggable(win, win.querySelector('.os-window-header'), 'videos-player');
  // each new window a little below and right of the one before, so none hides another
  const left = parseInt(win.style.left, 10);
  const top = parseInt(win.style.top, 10);
  if (Number.isFinite(left) && Number.isFinite(top)) {
    win.style.left = `${left + ((n - 2) % 8) * CASCADE_PX}px`;
    win.style.top = `${top + ((n - 2) % 8) * CASCADE_PX}px`;
  }
  win.addEventListener('keydown', (e) => onPlayerKey(dockId, e));
  return win;
}

function onPlayerKey(dockId, e) {
  const p = _players.get(dockId);
  if (!p) return;
  if (e.key === 'Escape') {
    const openMenu = p.win.querySelector('.kbp-menu');
    if (openMenu) return;
    const openInfo = /** @type {HTMLElement | null} */ (p.win.querySelector('.kbp-info:not([hidden])'));
    if (openInfo) {
      e.preventDefault();
      e.stopPropagation();
      /** @type {HTMLElement | null} */ (p.win.querySelector('#kbp-info-btn'))?.click();
      return;
    }
    e.preventDefault();
    e.stopPropagation();
    closePlayer(dockId);
    return;
  }
  if (!p.controller) return;
  const pageKey = e.key === 'PageDown' || e.key === 'PageUp';
  if (pageKey && p.gallery.length > 1) {
    e.preventDefault();
    e.stopPropagation();
    go(dockId, p.index + (e.key === 'PageDown' ? 1 : -1));
    return;
  }
  p.controller.handleKey(e);
}

function go(dockId, i) {
  const p = _players.get(dockId);
  if (!p || i < 0 || i >= p.gallery.length || i === p.index) return;
  p.index = i;
  p.path = p.gallery[i].path;
  p.name = p.gallery[i].name;
  play(dockId);
}

function navButtons(dockId, body) {
  const p = _players.get(dockId);
  if (!p || p.gallery.length <= 1 || body.querySelector('.quicklook-nav-btn')) return;
  const mk = (cls, dir, label, path) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = `quicklook-nav-btn ${cls}`;
    b.title = label;
    b.setAttribute('aria-label', label);
    b.innerHTML = html`<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      const cur = _players.get(dockId);
      if (cur) go(dockId, cur.index + dir);
    });
    b.hidden = p.index + dir < 0 || p.index + dir >= p.gallery.length;
    return b;
  };
  body.prepend(mk('quicklook-prev-btn', -1, t('vapp.prev', 'Previous video'), 'm15 6-6 6 6 6'));
  body.append(mk('quicklook-next-btn', 1, t('vapp.next', 'Next video'), 'm9 6 6 6-6 6'));
}

async function play(dockId) {
  const p = _players.get(dockId);
  if (!p) return;
  const my = ++p.seq;
  try {
    p.controller?.destroy();
  } catch (err) {
    console.warn('Player cleanup failed:', err);
  }
  p.controller = null;
  const title = /** @type {HTMLElement} */ (p.win.querySelector('.vapp-film-title'));
  const meta = /** @type {HTMLElement} */ (p.win.querySelector('[data-vapp-meta]'));
  const stage = /** @type {HTMLElement} */ (p.win.querySelector('[data-vapp-stage]'));
  title.textContent = p.name;
  title.title = p.name; // the whole name on hover when the bar cuts it short
  meta.textContent = t('ui.loading', 'Loading…');
  meta.removeAttribute('title');
  if (dm()?.windows?.[dockId]) dm().windows[dockId].title = p.name;
  noteOpened(p.path);
  const stale = () => my !== p.seq || !_players.has(dockId);
  try {
    const res = await api.get(`/api/fs/preview?path=${encodeURIComponent(p.path)}`);
    if (stale()) return;
    const { renderMediaPlayer } = await import('../player/player.js');
    if (stale()) return;
    const controller = await renderMediaPlayer(stage, {
      path: p.path,
      name: p.name,
      kind: 'video',
      res,
      metaEl: meta,
      gallery: p.gallery,
      index: p.index,
      sizeText: (b) => formatBytes(b, { decimals: 2 }),
      stale,
      navigate: (dir) => go(dockId, p.index + dir),
      openIndex: (i) => go(dockId, i),
      openPath: (path, name) => {
        const i = p.gallery.findIndex((g) => g.path === path);
        if (i >= 0) return go(dockId, i);
        p.gallery = [...p.gallery, { path, name }];
        go(dockId, p.gallery.length - 1);
      },
      download: () => download(p.path, p.name),
      addGalleryNav: (el) => navButtons(dockId, el),
      from: p.from,
    });
    p.from = undefined; // only the first film: the next one in the gallery asks again
    if (stale()) {
      controller?.destroy();
      return;
    }
    p.controller = controller;
    p.win.querySelector('.kbp-player')?.focus?.();
  } catch (err) {
    if (stale()) return;
    meta.textContent = '';
    stage.innerHTML = html`<div class="quicklook-unplayable" role="alert"><div class="quicklook-unplayable-title">${t('vapp.open_failed', "This video couldn't be opened.")}</div><div class="quicklook-unplayable-text">${/** @type {any} */ (err)?.message || ''}</div></div>`;
  }
}

function download(path, name) {
  const a = document.createElement('a');
  a.href = signedUrl(`/api/fs/download?path=${encodeURIComponent(path)}`, SHORT_URL_SECS);
  a.download = name || 'video';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/** Tells the NAS a file was opened, for the person's recent files (a convenience: failures say nothing). */
function noteOpened(path) {
  Promise.resolve()
    .then(() => api.post('/api/fs/recent', { path }))
    .catch(() => {});
}

/**
 * Plays a film in a Videos window of its own. The same film already open comes forward instead.
 * opts.gallery: the films around it (a folder's videos) for next and previous; opts.from: 'start'
 * or 'resume' when the person already chose (the detail page's buttons), else the player asks.
 */
export function openVideo(path, name, opts = /** @type {{gallery?: any[], from?: string}} */ ({})) {
  for (const [id, p] of _players) {
    if (p.path === path) {
      show(p.win, id, p.name);
      syncPlayerFullscreen(p.win, true);
      return p.win;
    }
  }
  const shown = name || String(path).split('/').filter(Boolean).pop() || path;
  let gallery = Array.isArray(opts.gallery) ? opts.gallery.filter((g) => g && g.path) : [];
  let index = gallery.findIndex((g) => g.path === path);
  if (index < 0) {
    gallery = [{ path, name: shown }, ...gallery];
    index = 0;
  }
  const n = freeNumber();
  const dockId = `${DOCK_ID}-${n}`;
  const win = playerWindow(dockId, n, shown);
  _players.set(dockId, { win, path, name: shown, gallery, index, controller: null, seq: 0, from: opts.from });
  show(win, dockId, shown, () => closePlayer(dockId));
  syncPlayerFullscreen(win, true);
  const d = dm();
  if (d?.windows?.[dockId]) d.windows[dockId].transient = true; // not reopened after a reload
  play(dockId);
  return win;
}

const VIDEO_NAME = /\.(mp4|m4v|mkv|webm|mov|avi|m2ts|mts|wmv|mpe?g|3gp|ogv)$/i;

/**
 * A video opened from File Explorer (or search): it plays in a Videos window, with the other videos
 * of the folder the explorer shows for next and previous.
 */
export function openFromFiles(path, name = null, fileList = null) {
  let list = Array.isArray(fileList) ? fileList : null;
  const fm = /** @type {any} */ (window).getActiveFmInstance?.();
  if (!list && fm && Array.isArray(fm.fileList) && fm.fileList.some((f) => f && f.path === path)) list = fm.fileList;
  const gallery = (list || [])
    .filter((f) => f && !f.is_dir && f.path && VIDEO_NAME.test(f.name || ''))
    .map((f) => ({ path: f.path, name: f.name }));
  return openVideo(path, name || String(path).split('/').pop(), { gallery });
}

/** The open player windows (for tests and the dock). */
export function openPlayers() {
  return [..._players.keys()];
}

/** Closes every Videos window (tests; signing out). */
export function closeAllVideos() {
  [..._players.keys()].forEach(closePlayer);
  closeHome();
}
setStateHooks(DOCK_ID, {
  serializeState: () => {
    const win = document.getElementById(HOME_ID);
    const inSettings = Boolean(win?.querySelector?.('[data-vapp-settings]:not([hidden])'));
    return { v: 1, view: inSettings ? 'settings' : 'home' };
  },
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    // Restore library or settings view only; never auto-play video on refresh.
    if (snap.view === 'settings') _home?.settings?.();
    else _home?.home?.();
  },
});
