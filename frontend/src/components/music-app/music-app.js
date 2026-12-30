/**
 * Kiboto's first-party built-in Music desktop & Mobile 2.0 app (lazy-loaded: 0 B desktop boot cost).
 *
 * - Home, Albums, Artists, Playlists, and instant SQLite FTS5 Search
 * - Album & Artist detail views, multi-disc track lists, format/bitrate pills, playlist management
 * - Now Playing transport bar with synced LRC lyrics drawer, Queue drawer, ReplayGain toggle,
 *   Cast device picker (when Cast is enabled), and scoped keyboard shortcuts
 * - Playback lives in the singleton `audio-engine.js` and persists via `mini-player.js` after closing
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { bringToFront, makeDraggable, toggleWindowMaximize } from '../dock.js';
import {
  addToQueue,
  coverArtUrl,
  cycleRepeat,
  getState,
  next,
  playTracks,
  prev,
  seek,
  seekBy,
  setVolume,
  setWindowVisible,
  toggleMute,
  togglePlay,
  toggleShuffle,
  updateTrackStar,
} from './audio-engine.js';
import {
  clearLyricsCache,
  fetchLyrics,
  formatTime,
  handleDrawerClick,
  lyricsBodyHtml,
  queueBodyHtml,
  syncActiveLyricDom,
} from './lyrics-drawer.js';
import { initMiniPlayer } from './mini-player.js';
import {
  albumDetailHtml,
  albumsViewHtml,
  artistDetailHtml,
  artistsViewHtml,
  homeViewHtml,
  playlistsViewHtml,
  searchViewHtml,
  setupViewHtml,
} from './music-views.js';
import '../../styles/music-lazy.css';

await loadTexts('music');

export const WIN_ID = 'music-window';
export const DOCK_ID = 'music';
const ICON = '#i-music';

const dm = () => /** @type {any} */ (window).DockManager;
const phoneShell = () => /** @type {any} */ (globalThis).kibotoPhoneShell;

let _tab = 'home'; // home | albums | artists | playlists | search
/** @type {any} */
let _status = null;
/** @type {any} */
let _browse = null;
/** @type {any} */
let _albumsData = null;
let _albumSort = 'newest';
let _albumQuery = '';
let _albumGenre = '';
let _albumOffset = 0;
/** @type {any} */
let _artistsData = null;
let _artistQuery = '';
let _artistOffset = 0;
/** @type {any[]} */
let _playlists = [];
/** @type {any} */
let _activePlaylist = null;
let _searchQuery = '';
/** @type {any} */
let _searchResults = null;
/** @type {{kind: 'album'|'artist', data: any} | null} */
let _detail = null;
/** @type {string[]} */
let _history = [];

let _drawer = ''; // '' | 'lyrics' | 'queue'
let _lyricsTrackId = '';
let _lyricsData = null;
let _lyricsLoading = false;
let _castEnabled = false;
/** @type {any[]} */
let _castDevices = [];
let _pickerTrackId = '';
let _lastError = '';
let _authAppBound = false;
let _appUserId = '';

let _unsubState = null;
let _searchTimer = null;
let _filterTimer = null;
let _keyBound = false;

function ctxTracks(ctx) {
  if (ctx === 'album' && _detail?.kind === 'album') return _detail.data.tracks || [];
  if (ctx === 'artist-top' && _detail?.kind === 'artist') return _detail.data.top_tracks || [];
  if (ctx === 'artist-similar' && _detail?.kind === 'artist') return _detail.data.similar_tracks || [];
  if (ctx === 'playlist' && _activePlaylist) return _activePlaylist.tracks || [];
  if (ctx === 'starred') return _browse?.starred_tracks || [];
  if (ctx === 'search') return _searchResults?.tracks || [];
  return [];
}

function controlsHtml() {
  const ctl = (act, cls, key, words) =>
    html`<button type="button" class="win-btn ${cls}" data-mus-win="${act}" title="${t(key, words)}" data-i18n-title="${key}" aria-label="${t(key, words)}" data-i18n-aria-label="${key}"></button>`;
  return html`<div class="os-window-controls">
    ${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}${ctl('max', 'max-btn', 'ui.maximize', 'Maximize')}${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}
  </div>`;
}

function navItems() {
  return [
    ['home', t('musapp.nav_home', 'Home'), '/zi-sprite.svg#zi-music'],
    ['albums', t('musapp.albums', 'Albums'), '/zi-sprite.svg#zi-disc-3'],
    ['artists', t('musapp.artists', 'Artists'), '/zi-sprite.svg#zi-headphones'],
    ['playlists', t('musapp.playlists', 'Playlists'), '/zi-sprite.svg#zi-clipboard-list'],
    ['search', t('musapp.search', 'Search'), '#i-search'],
  ];
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${WIN_ID}" class="os-window music-window" role="dialog" aria-labelledby="musapp-title" data-phone-head="1">
      <div class="os-window-header">
        <div class="os-window-title">
          <svg class="ic mus-title-ic" aria-hidden="true"><use href="${ICON}"/></svg>
          <span id="musapp-title">${t('musapp.title', 'Music')}</span>
        </div>
        ${controlsHtml()}
      </div>
      <div class="mus-shell">
        <nav class="mus-nav" aria-label="${t('musapp.navigation', 'Music sections')}" data-mus-nav-wrap></nav>
        <div class="mus-content-wrap">
          <div class="mus-main" data-mus-main></div>
          <aside class="mus-drawer" data-mus-drawer hidden aria-label="${t('musapp.now_playing_drawer', 'Lyrics and queue')}">
            <div class="mus-drawer-tabs" role="tablist">
              <button type="button" class="btn-pill-toggle is-small" role="tab" data-mus-drawer-tab="lyrics">${t('musapp.lyrics', 'Lyrics')}</button>
              <button type="button" class="btn-pill-toggle is-small" role="tab" data-mus-drawer-tab="queue">${t('musapp.queue', 'Queue')}</button>
              <button type="button" class="mus-icon-btn mus-drawer-close" data-mus-drawer-close="1" aria-label="${t('diagnostics.close_btn', 'Close')}" title="${t('diagnostics.close_btn', 'Close')}">×</button>
            </div>
            <div class="mus-drawer-body" data-mus-drawer-body></div>
          </aside>
        </div>
      </div>
      <div class="mus-picker-backdrop" data-mus-picker hidden></div>
      <footer class="mus-transport" data-mus-transport aria-label="${t('musapp.playback_controls', 'Playback controls')}"></footer>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  makeDraggable(win, win.querySelector('.os-window-header'), DOCK_ID);
  win.querySelector('[data-mus-win="min"]')?.addEventListener('click', () => hideWindow('min'));
  win.querySelector('[data-mus-win="max"]')?.addEventListener('click', () => toggleWindowMaximize(win, DOCK_ID));
  win.querySelector('[data-mus-win="close"]')?.addEventListener('click', () => hideWindow('close'));
  win.addEventListener('mousedown', () => bringToFront(win));

  win.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target) return;
    handleClick(target);
  });
  win.addEventListener('input', (e) => {
    const target = /** @type {HTMLInputElement | null} */ (e.target);
    if (!target) return;
    handleInput(target);
  });
  win.addEventListener('submit', (e) => {
    const form = /** @type {HTMLFormElement | null} */ (e.target);
    if (!form) return;
    if (form.matches('[data-mus-pl-create]')) {
      e.preventDefault();
      const input = /** @type {HTMLInputElement | null} */ (form.querySelector('input[name="name"]'));
      const name = (input?.value || '').trim();
      if (name)
        createPlaylist(name).then(() => {
          if (input) input.value = '';
        });
    }
  });

  return win;
}

function hideWindow(how) {
  if (_keyBound) {
    document.removeEventListener('keydown', onKeyDown);
    _keyBound = false;
  }
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  phoneShell()?.clearHeader?.(WIN_ID);
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (d) {
    if (how === 'close') d.unregister(DOCK_ID);
    else d.minimize(DOCK_ID);
  }
  setWindowVisible(false);
}

function showWindow() {
  const win = ensureWindow();
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]?.el) d.register(DOCK_ID, win, ICON, t('musapp.title', 'Music'));
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = () => hideWindow('close');
    d.restore(DOCK_ID);
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.display = 'flex';
  bringToFront(win);
  if (!_keyBound) {
    _keyBound = true;
    document.addEventListener('keydown', onKeyDown);
  }
  setWindowVisible(true);
  syncPhoneHeader();
}

function syncPhoneHeader() {
  const shell = phoneShell();
  if (!shell?.setHeader) return;
  if (_detail?.kind === 'album') {
    shell.setHeader({
      pageId: WIN_ID,
      title: _detail.data.album?.name || t('musapp.album', 'Album'),
      onBack: () => goBack(),
    });
  } else if (_detail?.kind === 'artist') {
    shell.setHeader({
      pageId: WIN_ID,
      title: _detail.data.artist?.name || t('musapp.artist', 'Artist'),
      onBack: () => goBack(),
    });
  } else if (_tab === 'playlists' && _activePlaylist?.playlist) {
    shell.setHeader({
      pageId: WIN_ID,
      title: _activePlaylist.playlist.name,
      onBack: () => {
        _activePlaylist = null;
        renderMain();
        syncPhoneHeader();
      },
    });
  } else {
    shell.clearHeader?.(WIN_ID);
  }
}

function renderNav() {
  const wrap = document.querySelector(`#${WIN_ID} [data-mus-nav-wrap]`);
  if (!wrap) return;
  wrap.innerHTML = html`${navItems().map(
    ([id, label, icon]) =>
      html`<button type="button" class="mus-nav-btn ${_tab === id && !_detail ? 'is-active' : ''}" data-mus-nav="${id}" aria-current="${_tab === id && !_detail ? 'page' : 'false'}">
        <svg class="zi" aria-hidden="true"><use href="${icon}"/></svg>
        <span>${label}</span>
      </button>`
  )}`;
}

function renderMain() {
  const main = document.querySelector(`#${WIN_ID} [data-mus-main]`);
  if (!main) return;
  renderNav();
  const curId = getState().track?.id || '';
  if (_status && (!_status.on || !_status.songs)) {
    main.innerHTML = setupViewHtml(_status);
    return;
  }
  if (_detail?.kind === 'album') {
    main.innerHTML = albumDetailHtml(_detail.data, curId);
    return;
  }
  if (_detail?.kind === 'artist') {
    main.innerHTML = artistDetailHtml(_detail.data, curId);
    return;
  }
  if (_tab === 'home') {
    main.innerHTML = _browse
      ? homeViewHtml(_browse, curId)
      : html`<div class="mus-empty-inline">${t('musapp.loading', 'Loading library…')}</div>`;
  } else if (_tab === 'albums') {
    main.innerHTML = albumsViewHtml(_albumsData, _albumSort, _albumQuery, _albumGenre);
  } else if (_tab === 'artists') {
    main.innerHTML = artistsViewHtml(_artistsData, _artistQuery);
  } else if (_tab === 'playlists') {
    main.innerHTML = playlistsViewHtml(_playlists, _activePlaylist, curId);
  } else if (_tab === 'search') {
    main.innerHTML = searchViewHtml(_searchQuery, _searchResults, curId);
  }
}

function renderDrawer(st = getState()) {
  const drawer = /** @type {HTMLElement | null} */ (document.querySelector(`#${WIN_ID} [data-mus-drawer]`));
  const body = document.querySelector(`#${WIN_ID} [data-mus-drawer-body]`);
  if (!drawer || !body) return;
  drawer.hidden = !_drawer;
  if (!_drawer) return;
  drawer.querySelectorAll('[data-mus-drawer-tab]').forEach((btn) => {
    const active = btn.getAttribute('data-mus-drawer-tab') === _drawer;
    btn.classList.toggle('is-primary', active);
    btn.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  if (_drawer === 'lyrics') {
    body.innerHTML = lyricsBodyHtml(st.track, _lyricsData, st.currentTime, _lyricsLoading);
  } else {
    body.innerHTML = queueBodyHtml(st);
  }
}

function renderTransport(st = getState()) {
  const bar = document.querySelector(`#${WIN_ID} [data-mus-transport]`);
  if (!bar) return;
  const tr = st.track;
  const dur = st.duration || tr?.duration || 0;
  const cur = Math.min(dur || st.currentTime, st.currentTime || 0);
  const playLabel = st.playing ? t('musapp.pause', 'Pause') : t('musapp.play', 'Play');
  const playIcon = st.playing ? '/zi-sprite.svg#zi-pause' : '/zi-sprite.svg#zi-play';
  const volIcon = st.muted || st.volume === 0 ? '/zi-sprite.svg#zi-volume-x' : '/zi-sprite.svg#zi-volume-2';
  const repLabel =
    st.repeat === 'one'
      ? t('musapp.repeat_one', 'Repeat one')
      : st.repeat === 'all'
        ? t('musapp.repeat_all', 'Repeat all')
        : t('musapp.repeat_off', 'Repeat off');
  const cover = tr ? coverArtUrl(tr.cover_id, 96) : '';

  bar.innerHTML = html`<div class="mus-tp-track">
      ${
        tr
          ? html`<button type="button" class="mus-tp-cover-btn" data-mus-open-album="${tr.album_id}" title="${tr.album}">
                ${
                  cover
                    ? html`<img class="mus-tp-art" src="${cover}" alt="" decoding="async" />`
                    : html`<span class="mus-tp-art mus-art-fallback" aria-hidden="true"><svg class="zi"><use href="/zi-sprite.svg#zi-music"/></svg></span>`
                }
              </button>
              <div class="mus-tp-info">
                <button type="button" class="mus-tp-title" data-mus-open-album="${tr.album_id}">${tr.title}</button>
                <button type="button" class="mus-tp-artist" data-mus-open-artist="${tr.artist_id}">${tr.artist}</button>
              </div>
              <button type="button" class="mus-icon-btn ${tr.starred ? 'is-starred' : ''}" data-mus-star="${tr.id}" aria-pressed="${tr.starred ? 'true' : 'false'}" title="${tr.starred ? t('musapp.unstar', 'Remove favorite') : t('musapp.star', 'Add to favorites')}" aria-label="${tr.starred ? t('musapp.unstar', 'Remove favorite') : t('musapp.star', 'Add to favorites')}">
                <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-star"/></svg>
              </button>`
          : html`<div class="mus-tp-idle">${t('musapp.idle_hint', 'Choose a track to play')}</div>`
      }
      ${
        st.error
          ? html`<span class="mus-tp-err" role="status">${t('musapp.playback_error', 'Could not play this track.')}</span>`
          : ''
      }
      }
    </div>
    <div class="mus-tp-center">
      <div class="mus-tp-btns">
        <button type="button" class="mus-icon-btn ${st.shuffle ? 'is-on' : ''}" data-mus-tp="shuffle" aria-pressed="${st.shuffle ? 'true' : 'false'}" title="${t('musapp.shuffle', 'Shuffle')}" aria-label="${t('musapp.shuffle', 'Shuffle')}">⇄</button>
        <button type="button" class="mus-icon-btn" data-mus-tp="prev" ${!tr ? 'disabled' : ''} title="${!tr ? t('musapp.nothing_playing', 'No track playing') : t('musapp.prev', 'Previous track')}" aria-label="${t('musapp.prev', 'Previous track')}">
          <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-skip-back"/></svg>
        </button>
        <button type="button" class="mus-play-btn" data-mus-tp="toggle" ${!tr ? 'disabled' : ''} title="${!tr ? t('musapp.nothing_playing', 'No track playing') : playLabel}" aria-label="${playLabel}">
          <svg class="zi" aria-hidden="true"><use href="${playIcon}"/></svg>
        </button>
        <button type="button" class="mus-icon-btn" data-mus-tp="next" ${!tr ? 'disabled' : ''} title="${!tr ? t('musapp.nothing_playing', 'No track playing') : t('musapp.next', 'Next track')}" aria-label="${t('musapp.next', 'Next track')}">
          <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-skip-forward"/></svg>
        </button>
        <button type="button" class="mus-icon-btn ${st.repeat !== 'off' ? 'is-on' : ''}" data-mus-tp="repeat" aria-pressed="${st.repeat !== 'off' ? 'true' : 'false'}" title="${repLabel}" aria-label="${repLabel}">
          <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-repeat"/></svg>${st.repeat === 'one' ? html`<span class="mus-rep-one">1</span>` : ''}
        </button>
      </div>
      <div class="mus-tp-scrub">
        <span class="mus-time" data-mus-elapsed>${formatTime(cur)}</span>
        <input type="range" class="mus-seek" data-mus-seek min="0" max="${Math.max(1, Math.floor(dur))}" value="${Math.floor(cur)}" ${!tr ? 'disabled' : ''} aria-label="${t('musapp.seek', 'Playback position')}" />
        <span class="mus-time" data-mus-dur>${formatTime(dur)}</span>
      </div>
    </div>
    <div class="mus-tp-right">
      <button type="button" class="mus-icon-btn ${_drawer === 'lyrics' ? 'is-on' : ''}" data-mus-tp="lyrics" aria-pressed="${_drawer === 'lyrics' ? 'true' : 'false'}" title="${t('musapp.lyrics_shortcut', 'Lyrics (L)')}" aria-label="${t('musapp.lyrics', 'Lyrics')}">
        <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-mic"/></svg>
      </button>
      <button type="button" class="mus-icon-btn ${_drawer === 'queue' ? 'is-on' : ''}" data-mus-tp="queue" aria-pressed="${_drawer === 'queue' ? 'true' : 'false'}" title="${t('musapp.queue', 'Queue')}" aria-label="${t('musapp.queue', 'Queue')}">
        <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-clipboard-list"/></svg>
      </button>
      ${
        _castEnabled && tr
          ? html`<button type="button" class="mus-icon-btn" data-mus-tp="cast" title="${t('musapp.cast_track', 'Cast to speaker or TV')}" aria-label="${t('musapp.cast_track', 'Cast to speaker or TV')}">
              <svg class="zi" aria-hidden="true"><use href="#i-screen"/></svg>
            </button>`
          : ''
      }
      <button type="button" class="mus-icon-btn" data-mus-tp="mute" title="${st.muted ? t('musapp.unmute', 'Unmute') : t('musapp.mute', 'Mute')}" aria-label="${st.muted ? t('musapp.unmute', 'Unmute') : t('musapp.mute', 'Mute')}">
        <svg class="zi" aria-hidden="true"><use href="${volIcon}"/></svg>
      </button>
      <input type="range" class="mus-vol" data-mus-vol min="0" max="100" value="${Math.round((st.muted ? 0 : st.volume) * 100)}" aria-label="${t('musapp.volume', 'Volume')}" />
    </div>`;
}

function updateProgressFast(st) {
  const win = document.getElementById(WIN_ID);
  if (!win || !st.windowVisible) return;
  const elapsed = win.querySelector('[data-mus-elapsed]');
  const seekEl = /** @type {HTMLInputElement | null} */ (win.querySelector('[data-mus-seek]'));
  const dur = st.duration || st.track?.duration || 0;
  if (elapsed) elapsed.textContent = formatTime(st.currentTime);
  if (seekEl && document.activeElement !== seekEl) {
    seekEl.max = String(Math.max(1, Math.floor(dur)));
    seekEl.value = String(Math.floor(st.currentTime));
  }
  if (_drawer === 'lyrics' && _lyricsData?.synced?.length) {
    syncActiveLyricDom(win.querySelector('[data-mus-drawer-body]'), _lyricsData.synced, st.currentTime);
  }
}

async function ensureLyricsFor(trackId) {
  if (!trackId || (trackId === _lyricsTrackId && _lyricsData?.extras_enabled !== false)) return;
  _lyricsTrackId = trackId;
  _lyricsLoading = true;
  _lyricsData = null;
  if (_drawer === 'lyrics') renderDrawer();
  const data = await fetchLyrics(trackId);
  if (_lyricsTrackId === trackId) {
    _lyricsData = data;
    _lyricsLoading = false;
    if (_drawer === 'lyrics') renderDrawer();
  }
}

let _lastTrackId = '';
let _lastPlaying = false;
let _lastQueueLen = -1;
let _lastQueueIdx = -1;
let _lastShuffle = false;
let _lastRepeat = 'off';
let _lastRgMode = '';

function onEngineState(st) {
  const tid = st.track?.id || '';
  if (st.error && st.error !== _lastError) {
    showToast(t('musapp.playback_error', 'Could not play this track.'), 'error');
  }
  const errChanged = (st.error || '') !== _lastError;
  _lastError = st.error || '';
  const structural =
    tid !== _lastTrackId ||
    st.playing !== _lastPlaying ||
    st.queue.length !== _lastQueueLen ||
    st.queueIndex !== _lastQueueIdx ||
    st.shuffle !== _lastShuffle ||
    st.repeat !== _lastRepeat ||
    st.replayGainMode !== _lastRgMode ||
    errChanged;

  if (tid !== _lastTrackId) {
    _lastTrackId = tid;
    if (_drawer === 'lyrics' && tid) ensureLyricsFor(tid);
    highlightPlayingTrack(tid);
  }
  _lastPlaying = st.playing;
  _lastQueueLen = st.queue.length;
  _lastQueueIdx = st.queueIndex;
  _lastShuffle = st.shuffle;
  _lastRepeat = st.repeat;
  _lastRgMode = st.replayGainMode;

  if (structural) {
    renderTransport(st);
    if (_drawer) renderDrawer(st);
  } else {
    updateProgressFast(st);
  }
}

function highlightPlayingTrack(trackId) {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  win.querySelectorAll('.mus-track-row').forEach((row) => {
    const isNow = row.getAttribute('data-track-id') === trackId;
    row.classList.toggle('is-playing', isNow);
  });
}

async function loadStatusAndHome() {
  try {
    _status = await api.get('/api/music/status');
  } catch {
    _status = { on: false, songs: 0, admin: false, has_folders: false };
  }
  if (_status.on && _status.songs > 0) {
    try {
      _browse = await api.get('/api/music/browse');
    } catch {
      _browse = null;
    }
  }
  api
    .get('/api/cast/settings')
    .then((c) => {
      _castEnabled = !!(c && (c.enabled || c.on));
      renderTransport();
    })
    .catch(() => {});
  renderMain();
}

async function loadAlbums() {
  const qs = new URLSearchParams({
    sort: _albumGenre ? 'byGenre' : _albumSort,
    genre: _albumGenre,
    q: _albumQuery,
    offset: String(_albumOffset),
    limit: '48',
  });
  _albumsData = await api.get(`/api/music/albums?${qs.toString()}`).catch(() => ({
    items: [],
    total: 0,
    offset: 0,
    limit: 48,
  }));
  renderMain();
}

async function loadArtists() {
  const qs = new URLSearchParams({ q: _artistQuery, offset: String(_artistOffset), limit: '60' });
  _artistsData = await api.get(`/api/music/artists?${qs.toString()}`).catch(() => ({
    items: [],
    total: 0,
    offset: 0,
    limit: 60,
  }));
  renderMain();
}

async function loadPlaylists() {
  const res = await api.get('/api/music/playlists').catch(() => ({ items: [] }));
  _playlists = res.items || [];
  renderMain();
}

async function openAlbum(albumId, pushHistory = true) {
  if (pushHistory) _history.push(_detail ? `${_detail.kind}:${_detail.data[_detail.kind]?.id}` : `tab:${_tab}`);
  const data = await api.get(`/api/music/albums/${encodeURIComponent(albumId)}`).catch(() => null);
  if (!data) return;
  _detail = { kind: 'album', data };
  renderMain();
  syncPhoneHeader();
}

async function openArtist(artistId, pushHistory = true) {
  if (pushHistory) _history.push(_detail ? `${_detail.kind}:${_detail.data[_detail.kind]?.id}` : `tab:${_tab}`);
  const data = await api.get(`/api/music/artists/${encodeURIComponent(artistId)}`).catch(() => null);
  if (!data) return;
  _detail = { kind: 'artist', data };
  renderMain();
  syncPhoneHeader();
}

async function openPlaylist(playlistId) {
  const data = await api.get(`/api/music/playlists/${encodeURIComponent(playlistId)}`).catch(() => null);
  if (!data) return;
  _activePlaylist = data;
  renderMain();
  syncPhoneHeader();
}

function goBack() {
  const prevEntry = _history.pop();
  if (!prevEntry || prevEntry.startsWith('tab:')) {
    _detail = null;
    if (prevEntry) _tab = prevEntry.slice(4);
    renderMain();
    syncPhoneHeader();
    return;
  }
  const [kind, id] = prevEntry.split(':');
  if (kind === 'album') openAlbum(id, false);
  else if (kind === 'artist') openArtist(id, false);
  else {
    _detail = null;
    renderMain();
    syncPhoneHeader();
  }
}

async function switchTab(tab) {
  _tab = tab;
  _detail = null;
  _history = [];
  if (tab === 'playlists') _activePlaylist = null;
  renderMain();
  syncPhoneHeader();
  if (tab === 'home' && !_browse) await loadStatusAndHome();
  else if (tab === 'albums') await loadAlbums();
  else if (tab === 'artists') await loadArtists();
  else if (tab === 'playlists') await loadPlaylists();
  else if (tab === 'search') {
    const inp = /** @type {HTMLInputElement | null} */ (document.getElementById('mus-search-input'));
    inp?.focus();
  }
}

async function createPlaylist(name, initialTrackIds = []) {
  try {
    const created = await api.post('/api/music/playlists', { name, song_ids: initialTrackIds });
    showToast(t('musapp.playlist_created', 'Playlist created'), 'success');
    await loadPlaylists();
    if (_tab === 'playlists' && created?.playlist?.id) openPlaylist(created.playlist.id);
    return created?.playlist;
  } catch {
    showToast(t('musapp.playlist_error', 'Could not save playlist'), 'error');
    return null;
  }
}

async function toggleStar(trackId) {
  try {
    const res = await api.post(`/api/music/track/${encodeURIComponent(trackId)}/star`);
    const starred = !!res.starred;
    updateTrackStar(trackId, starred);
    for (const list of [
      _detail?.data?.tracks,
      _detail?.data?.top_tracks,
      _detail?.data?.similar_tracks,
      _activePlaylist?.tracks,
      _browse?.starred_tracks,
      _searchResults?.tracks,
    ]) {
      if (Array.isArray(list)) {
        const item = list.find((tr) => tr.id === trackId);
        if (item) item.starred = starred;
      }
    }
    const win = document.getElementById(WIN_ID);
    win?.querySelectorAll(`[data-mus-star="${CSS.escape(trackId)}"]`).forEach((btn) => {
      btn.classList.toggle('is-starred', starred);
      btn.setAttribute('aria-pressed', starred ? 'true' : 'false');
    });
  } catch {
    showToast(t('musapp.star_error', 'Could not update favorite'), 'error');
  }
}

async function openPlaylistPicker(trackId) {
  _pickerTrackId = trackId;
  if (!_playlists.length) {
    const res = await api.get('/api/music/playlists').catch(() => ({ items: [] }));
    _playlists = res.items || [];
  }
  const own = _playlists.filter((p) => p.editable);
  const host = /** @type {HTMLElement | null} */ (document.querySelector(`#${WIN_ID} [data-mus-picker]`));
  if (!host) return;
  host.hidden = false;
  host.innerHTML = html`<div class="mus-picker-card" role="dialog" aria-label="${t('musapp.add_to_playlist', 'Add to playlist')}">
    <div class="mus-picker-head">
      <strong>${t('musapp.add_to_playlist', 'Add to playlist')}</strong>
      <button type="button" class="mus-icon-btn" data-mus-picker-close="1" aria-label="${t('diagnostics.close_btn', 'Close')}" title="${t('diagnostics.close_btn', 'Close')}">×</button>
    </div>
    <div class="mus-picker-list">
      ${
        own.length
          ? own.map(
              (pl) =>
                html`<button type="button" class="mus-picker-row" data-mus-pick-pl="${pl.id}">
                  <span>${pl.name}</span>
                  <span class="mus-count-muted">${pl.song_count}</span>
                </button>`
            )
          : html`<div class="mus-empty-inline">${t('musapp.no_own_playlists', 'No playlists yet.')}</div>`
      }
    </div>
    <div class="mus-picker-new">
      <input type="text" class="mus-filter-in" data-mus-picker-name placeholder="${t('musapp.new_playlist_ph', 'New playlist name…')}" aria-label="${t('musapp.new_playlist_ph', 'New playlist name…')}" />
      <button type="button" class="btn-pill-toggle is-primary is-small" data-mus-picker-create="1">${t('musapp.create_and_add', 'Create & add')}</button>
    </div>
  </div>`;
}

function closePicker() {
  _pickerTrackId = '';
  const host = /** @type {HTMLElement | null} */ (document.querySelector(`#${WIN_ID} [data-mus-picker]`));
  if (host) {
    host.hidden = true;
    host.innerHTML = '';
  }
}

async function castToDevice(dev) {
  const st = getState();
  const tr = st.track;
  if (!tr || !dev?.id) return;
  try {
    await api.post(`/api/music/track/${encodeURIComponent(tr.id)}/cast`, {
      device: dev.id,
      start: Math.max(0, Math.floor(st.currentTime || 0)),
    });
    showToast(t('musapp.cast_started', 'Casting to {name}', { name: dev.name }), 'success');
  } catch {
    showToast(t('musapp.cast_failed', 'Could not start Cast playback.'), 'error');
  }
}

async function openCastPicker() {
  const tr = getState().track;
  if (!tr) return;
  try {
    const res = await api.get('/api/cast/devices');
    const devices = res?.devices || [];
    if (!devices.length) {
      showToast(t('musapp.cast_no_devices', 'No Cast speakers or TVs found on your network.'), 'info');
      return;
    }
    if (devices.length === 1) {
      await castToDevice(devices[0]);
      return;
    }
    _castDevices = devices;
    const host = /** @type {HTMLElement | null} */ (document.querySelector(`#${WIN_ID} [data-mus-picker]`));
    if (!host) return;
    host.hidden = false;
    host.innerHTML = html`<div class="mus-picker-card" role="dialog" aria-label="${t('musapp.cast_pick_title', 'Choose a speaker or TV')}">
      <div class="mus-picker-head">
        <strong>${t('musapp.cast_pick_title', 'Choose a speaker or TV')}</strong>
        <button type="button" class="mus-icon-btn" data-mus-picker-close="1" aria-label="${t('diagnostics.close_btn', 'Close')}" title="${t('diagnostics.close_btn', 'Close')}">×</button>
      </div>
      <div class="mus-picker-list">
        ${devices.map(
          (dev) =>
            html`<button type="button" class="mus-picker-row" data-mus-pick-cast="${dev.id}">
              <span>${dev.name}</span>
              <span class="mus-count-muted">${dev.kind || ''}</span>
            </button>`
        )}
      </div>
    </div>`;
  } catch {
    showToast(t('musapp.cast_failed', 'Could not start Cast playback.'), 'error');
  }
}

function handleClick(target) {
  if (target.closest('[data-mus-drawer-body]') && handleDrawerClick(target)) {
    renderDrawer();
    return;
  }
  const nav = target.closest('[data-mus-nav]');
  if (nav) {
    switchTab(nav.getAttribute('data-mus-nav'));
    return;
  }
  if (target.closest('[data-mus-back]')) {
    goBack();
    return;
  }
  if (target.closest('[data-mus-pl-back]')) {
    _activePlaylist = null;
    renderMain();
    syncPhoneHeader();
    return;
  }
  const openAl = target.closest('[data-mus-open-album]');
  if (openAl && !target.closest('[data-mus-play-album]')) {
    openAlbum(openAl.getAttribute('data-mus-open-album'));
    return;
  }
  const playAl = target.closest('[data-mus-play-album]');
  if (playAl) {
    const id = playAl.getAttribute('data-mus-play-album');
    api
      .get(`/api/music/albums/${encodeURIComponent(id)}`)
      .then((d) => {
        if (d?.tracks?.length) playTracks(d.tracks, 0);
      })
      .catch(() => {});
    return;
  }
  const openAr = target.closest('[data-mus-open-artist]');
  if (openAr) {
    openArtist(openAr.getAttribute('data-mus-open-artist'));
    return;
  }
  const openPl = target.closest('[data-mus-open-pl]');
  if (openPl) {
    openPlaylist(openPl.getAttribute('data-mus-open-pl'));
    return;
  }
  const playIdx = target.closest('[data-mus-play-idx]');
  if (playIdx) {
    const tracks = ctxTracks(playIdx.getAttribute('data-mus-ctx'));
    const idx = Number(playIdx.getAttribute('data-mus-play-idx')) || 0;
    if (tracks.length) playTracks(tracks, idx);
    return;
  }
  const playCtx = target.closest('[data-mus-play-ctx]');
  if (playCtx) {
    const tracks = ctxTracks(playCtx.getAttribute('data-mus-play-ctx'));
    if (tracks.length) playTracks(tracks, 0, { shuffle: false });
    return;
  }
  const shufCtx = target.closest('[data-mus-shuffle-ctx]');
  if (shufCtx) {
    const tracks = ctxTracks(shufCtx.getAttribute('data-mus-shuffle-ctx'));
    if (tracks.length) playTracks(tracks, Math.floor(Math.random() * tracks.length), { shuffle: true });
    return;
  }
  const queueCtx = target.closest('[data-mus-queue-ctx]');
  if (queueCtx) {
    const tracks = ctxTracks(queueCtx.getAttribute('data-mus-queue-ctx'));
    if (tracks.length) {
      addToQueue(tracks);
      showToast(t('musapp.added_to_queue', 'Added to queue'), 'success');
    }
    return;
  }
  const qTrack = target.closest('[data-mus-queue-track]');
  if (qTrack) {
    const tracks = ctxTracks(qTrack.getAttribute('data-mus-ctx'));
    const idx = Number(qTrack.getAttribute('data-mus-idx')) || 0;
    if (tracks[idx]) {
      addToQueue(tracks[idx]);
      showToast(t('musapp.added_to_queue', 'Added to queue'), 'success');
    }
    return;
  }
  const starBtn = target.closest('[data-mus-star]');
  if (starBtn) {
    toggleStar(starBtn.getAttribute('data-mus-star'));
    return;
  }
  const addPl = target.closest('[data-mus-add-pl]');
  if (addPl) {
    openPlaylistPicker(addPl.getAttribute('data-mus-add-pl'));
    return;
  }
  if (target.closest('[data-mus-picker-close]') || target.matches('[data-mus-picker]')) {
    closePicker();
    return;
  }
  const pickCast = target.closest('[data-mus-pick-cast]');
  if (pickCast) {
    const devId = pickCast.getAttribute('data-mus-pick-cast');
    const dev = _castDevices.find((d) => String(d.id) === String(devId));
    closePicker();
    if (dev) castToDevice(dev);
    return;
  }
  const pickPl = target.closest('[data-mus-pick-pl]');
  if (pickPl && _pickerTrackId) {
    const plId = pickPl.getAttribute('data-mus-pick-pl');
    const tid = _pickerTrackId;
    closePicker();
    api
      .put(`/api/music/playlists/${encodeURIComponent(plId)}`, { add_song_ids: [tid] })
      .then(() => {
        showToast(t('musapp.added_to_playlist', 'Added to playlist'), 'success');
        if (_tab === 'playlists') loadPlaylists();
      })
      .catch(() => showToast(t('musapp.playlist_error', 'Could not save playlist'), 'error'));
    return;
  }
  if (target.closest('[data-mus-picker-create]') && _pickerTrackId) {
    const inp = /** @type {HTMLInputElement | null} */ (document.querySelector(`#${WIN_ID} [data-mus-picker-name]`));
    const name = (inp?.value || '').trim();
    const tid = _pickerTrackId;
    if (name) {
      closePicker();
      createPlaylist(name, [tid]);
    }
    return;
  }
  const plRem = target.closest('[data-mus-pl-remove]');
  if (plRem && _activePlaylist?.playlist?.id) {
    const idx = Number(plRem.getAttribute('data-mus-pl-remove'));
    api
      .put(`/api/music/playlists/${encodeURIComponent(_activePlaylist.playlist.id)}`, { remove_indexes: [idx] })
      .then((res) => {
        _activePlaylist = res;
        renderMain();
      })
      .catch(() => {});
    return;
  }
  const plShare = target.closest('[data-mus-pl-share]');
  if (plShare) {
    const id = plShare.getAttribute('data-mus-pl-share');
    const nextShared = plShare.getAttribute('data-shared') !== '1';
    api
      .put(`/api/music/playlists/${encodeURIComponent(id)}`, { shared: nextShared })
      .then((res) => {
        _activePlaylist = res;
        renderMain();
      })
      .catch(() => {});
    return;
  }
  const plDel = target.closest('[data-mus-pl-delete]');
  if (plDel) {
    const id = plDel.getAttribute('data-mus-pl-delete');
    api
      .delete(`/api/music/playlists/${encodeURIComponent(id)}`)
      .then(() => {
        _activePlaylist = null;
        loadPlaylists();
        syncPhoneHeader();
      })
      .catch(() => {});
    return;
  }
  const genreBtn = target.closest('[data-mus-genre]');
  if (genreBtn) {
    _albumGenre = genreBtn.getAttribute('data-mus-genre') || '';
    _albumOffset = 0;
    _tab = 'albums';
    _detail = null;
    loadAlbums();
    return;
  }
  if (target.closest('[data-mus-clear-genre]')) {
    _albumGenre = '';
    _albumOffset = 0;
    loadAlbums();
    return;
  }
  const sortBtn = target.closest('[data-mus-album-sort]');
  if (sortBtn) {
    _albumSort = sortBtn.getAttribute('data-mus-album-sort') || 'newest';
    _albumGenre = '';
    _albumOffset = 0;
    loadAlbums();
    return;
  }
  const pageBtn = target.closest('[data-mus-page]');
  if (pageBtn && !(/** @type {HTMLButtonElement} */ (pageBtn).disabled)) {
    const dir = pageBtn.getAttribute('data-mus-page');
    _albumOffset = Math.max(0, _albumOffset + (dir === 'next' ? 48 : -48));
    loadAlbums();
    return;
  }
  const arPageBtn = target.closest('[data-mus-artist-page]');
  if (arPageBtn && !(/** @type {HTMLButtonElement} */ (arPageBtn).disabled)) {
    const dir = arPageBtn.getAttribute('data-mus-artist-page');
    _artistOffset = Math.max(0, _artistOffset + (dir === 'next' ? 60 : -60));
    loadArtists();
    return;
  }
  const actBtn = target.closest('[data-mus-act]');
  if (actBtn) {
    const act = actBtn.getAttribute('data-mus-act');
    if (act === 'open-settings') {
      import('../music-settings.js').then((m) => m.openMusicSettings()).catch(() => {});
    } else if (act === 'open-phone-setup') {
      /** @type {any} */ (window).openManagementSection?.('mgmt-pane-account');
    } else if (act === 'scan') {
      api
        .post('/api/music/own/scan')
        .then(() => {
          showToast(t('musapp.scan_started', 'Music library scan started'), 'info');
          loadStatusAndHome();
        })
        .catch(() => {});
    } else if (act === 'shuffle-all') {
      api
        .get('/api/music/tracks?filter=random&limit=50')
        .then((res) => {
          if (res?.items?.length) playTracks(res.items, 0, { shuffle: true });
        })
        .catch(() => {});
    }
    return;
  }
  const drawerTab = target.closest('[data-mus-drawer-tab]');
  if (drawerTab) {
    toggleDrawer(drawerTab.getAttribute('data-mus-drawer-tab'), true);
    return;
  }
  if (target.closest('[data-mus-drawer-close]')) {
    _drawer = '';
    renderDrawer();
    renderTransport();
    return;
  }
  const tp = target.closest('[data-mus-tp]');
  if (tp) {
    const kind = tp.getAttribute('data-mus-tp');
    if (kind === 'toggle') togglePlay();
    else if (kind === 'prev') prev();
    else if (kind === 'next') next();
    else if (kind === 'shuffle') toggleShuffle();
    else if (kind === 'repeat') cycleRepeat();
    else if (kind === 'mute') toggleMute();
    else if (kind === 'lyrics') toggleDrawer('lyrics');
    else if (kind === 'queue') toggleDrawer('queue');
    else if (kind === 'cast') openCastPicker();
  }
}

function handleInput(target) {
  if (target.matches('[data-mus-seek]')) {
    seek(Number(target.value) || 0);
    return;
  }
  if (target.matches('[data-mus-vol]')) {
    setVolume((Number(target.value) || 0) / 100);
    return;
  }
  if (target.matches('[data-mus-search-in]')) {
    _searchQuery = target.value;
    clearTimeout(_searchTimer);
    _searchTimer = setTimeout(async () => {
      const q = _searchQuery.trim();
      _searchResults = q
        ? await api.get(`/api/music/search?q=${encodeURIComponent(q)}&limit=24`).catch(() => null)
        : null;
      renderMain();
      const inp = /** @type {HTMLInputElement | null} */ (document.getElementById('mus-search-input'));
      if (inp) {
        inp.focus();
        inp.setSelectionRange(inp.value.length, inp.value.length);
      }
    }, 180);
    return;
  }
  if (target.matches('[data-mus-album-q]')) {
    _albumQuery = target.value;
    _albumOffset = 0;
    clearTimeout(_filterTimer);
    _filterTimer = setTimeout(() => loadAlbums(), 180);
    return;
  }
  if (target.matches('[data-mus-artist-q]')) {
    _artistQuery = target.value;
    _artistOffset = 0;
    clearTimeout(_filterTimer);
    _filterTimer = setTimeout(() => loadArtists(), 180);
  }
}

function toggleDrawer(kind, forceOpen = false) {
  _drawer = !forceOpen && _drawer === kind ? '' : kind;
  const st = getState();
  if (_drawer === 'lyrics' && st.track?.id) ensureLyricsFor(st.track.id);
  renderDrawer(st);
  renderTransport(st);
}

function isMusicWindowActive() {
  const win = document.getElementById(WIN_ID);
  if (!win || !win.classList.contains('open') || win.classList.contains('window-minimized')) return false;
  if (win.contains(document.activeElement)) return true;
  const openWins = [...document.querySelectorAll('.os-window.open:not(.window-minimized)')];
  if (!openWins.length) return false;
  const top = openWins.reduce(
    (best, el) =>
      (Number(getComputedStyle(el).zIndex) || 0) >= (Number(getComputedStyle(best).zIndex) || 0) ? el : best,
    openWins[0]
  );
  return top === win;
}

function onKeyDown(e) {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const el = /** @type {HTMLElement | null} */ (e.target);
  if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable)) {
    return;
  }
  if (!isMusicWindowActive()) return;
  if (e.key === ' ') {
    if (
      typeof el?.closest === 'function' &&
      el.closest('button, a, [role="button"], [role="tab"], [role="radio"], summary')
    )
      return;
    e.preventDefault();
    togglePlay();
  } else if (e.key === 'ArrowLeft' || e.key === 'j' || e.key === 'J') {
    e.preventDefault();
    seekBy(-10);
  } else if (e.key === 'ArrowRight' || e.key === 'k' || e.key === 'K') {
    e.preventDefault();
    seekBy(10);
  } else if (e.key === 'n' || e.key === 'N') {
    e.preventDefault();
    next();
  } else if (e.key === 'p' || e.key === 'P') {
    e.preventDefault();
    prev();
  } else if (e.key === 'l' || e.key === 'L') {
    e.preventDefault();
    toggleDrawer('lyrics');
  } else if (e.key === '/') {
    e.preventDefault();
    switchTab('search');
  }
}

function teardownMusicSession() {
  hideWindow('close');
  closePicker();
  clearLyricsCache();
  clearTimeout(_searchTimer);
  clearTimeout(_filterTimer);
  _tab = 'home';
  _status = null;
  _browse = null;
  _albumsData = null;
  _albumSort = 'newest';
  _albumQuery = '';
  _albumGenre = '';
  _albumOffset = 0;
  _artistsData = null;
  _artistQuery = '';
  _artistOffset = 0;
  _playlists = [];
  _activePlaylist = null;
  _searchQuery = '';
  _searchResults = null;
  _detail = null;
  _history = [];
  _drawer = '';
  _lyricsTrackId = '';
  _lyricsData = null;
  _lyricsLoading = false;
  _castEnabled = false;
  _castDevices = [];
  _pickerTrackId = '';
  _lastTrackId = '';
  _lastError = '';
}

function bindAppAuthTeardown() {
  if (_authAppBound) return;
  _authAppBound = true;
  KibotoEventBus.on('auth:logout', () => {
    _appUserId = '';
    teardownMusicSession();
  });
  KibotoEventBus.on('auth:required', () => {
    _appUserId = '';
    teardownMusicSession();
  });
  KibotoEventBus.on('session:user', (user) => {
    const nextId = user?.id != null ? String(user.id) : '';
    if (!nextId || (_appUserId && nextId !== _appUserId)) {
      teardownMusicSession();
    }
    _appUserId = nextId;
  });
}

export async function openMusicApp(opts = {}) {
  initMiniPlayer();
  bindAppAuthTeardown();
  if (!_unsubState) {
    _unsubState = KibotoEventBus.on('music:state', onEngineState);
  }
  showWindow();
  renderTransport();
  renderDrawer();
  await loadStatusAndHome();
  if (opts?.tab && ['home', 'albums', 'artists', 'playlists', 'search'].includes(opts.tab)) {
    await switchTab(opts.tab);
  }
  return document.getElementById(WIN_ID);
}

export function _resetMusicAppForTesting() {
  if (typeof _unsubState === 'function') _unsubState();
  _unsubState = null;
  if (_keyBound) {
    document.removeEventListener('keydown', onKeyDown);
    _keyBound = false;
  }
  clearTimeout(_searchTimer);
  clearTimeout(_filterTimer);
  _tab = 'home';
  _status = null;
  _browse = null;
  _albumsData = null;
  _artistsData = null;
  _playlists = [];
  _activePlaylist = null;
  _searchQuery = '';
  _searchResults = null;
  _detail = null;
  _history = [];
  _drawer = '';
  _lyricsTrackId = '';
  _lyricsData = null;
  _lyricsLoading = false;
  _castEnabled = false;
  _castDevices = [];
  _pickerTrackId = '';
  _lastTrackId = '';
  _lastError = '';
  _appUserId = '';
  document.getElementById(WIN_ID)?.remove();
}
