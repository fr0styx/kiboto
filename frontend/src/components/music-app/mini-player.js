/**
 * Persistent Dock Mini-Player (lazy-loaded with the Music app: 0 B initial boot cost).
 *
 * Subscribes to `KibotoEventBus` (`music:state`). Whenever a track is loaded and the Music window
 * is minimized or closed, renders a compact Now Playing pill docked above the desktop dock (or
 * as a slim bottom mini-bar on Mobile 2.0) with cover art, track/artist title, Play/Pause, Next,
 * Stop/Dismiss, and click-to-reopen the Music window.
 */
import { KibotoEventBus } from '../../event-bus.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { coverArtUrl, getState, next, stop, togglePlay } from './audio-engine.js';

export const MINI_ID = 'music-mini-player';

let _mounted = false;
let _unsub = null;

function ensureEl() {
  let el = document.getElementById(MINI_ID);
  if (el) return el;
  el = document.createElement('aside');
  el.id = MINI_ID;
  el.className = 'mus-mini';
  el.setAttribute('aria-label', t('musapp.mini_label', 'Now playing'));
  el.hidden = true;
  el.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement | null} */ (e.target)?.closest('[data-mini-act]');
    if (!btn) return;
    const act = btn.getAttribute('data-mini-act');
    if (act === 'open') KibotoEventBus.emit('app:open', { id: 'music' });
    else if (act === 'toggle') togglePlay();
    else if (act === 'next') next();
    else if (act === 'stop') stop();
  });
  document.body.appendChild(el);
  return el;
}

export function renderMiniPlayer(st = getState()) {
  const el = ensureEl();
  const track = st?.track;
  if (!track || st.windowVisible) {
    el.hidden = true;
    document.body.classList.remove('has-music-mini');
    return;
  }
  el.hidden = false;
  document.body.classList.add('has-music-mini');

  const cover = coverArtUrl(track.cover_id, 96);
  const dur = st.duration || track.duration || 0;
  const pct = dur > 0 ? Math.min(100, Math.max(0, Math.round((st.currentTime / dur) * 100))) : 0;
  const playLabel = st.playing ? t('musapp.pause', 'Pause') : t('musapp.play', 'Play');
  const playIcon = st.playing ? '/zi-sprite.svg#zi-pause' : '/zi-sprite.svg#zi-play';

  el.innerHTML = html`<div class="mus-mini-bar" data-pct="${pct}">
      <progress class="mus-mini-progress" max="100" value="${pct}" aria-hidden="true"></progress>
    </div>
    <div class="mus-mini-inner">
      <button type="button" class="mus-mini-main" data-mini-act="open" title="${t('musapp.reopen', 'Open Music')}">
        ${
          cover
            ? html`<img class="mus-mini-art" src="${cover}" alt="" decoding="async" />`
            : html`<span class="mus-mini-art mus-art-fallback" aria-hidden="true"><svg class="zi"><use href="/zi-sprite.svg#zi-music"/></svg></span>`
        }
        <span class="mus-mini-meta">
          <span class="mus-mini-title">${track.title}</span>
          <span class="mus-mini-artist">${track.artist}</span>
        </span>
      </button>
      <div class="mus-mini-ctrls">
        <button type="button" class="mus-icon-btn" data-mini-act="toggle" aria-label="${playLabel}" title="${playLabel}">
          <svg class="zi" aria-hidden="true"><use href="${playIcon}"/></svg>
        </button>
        <button type="button" class="mus-icon-btn" data-mini-act="next" aria-label="${t('musapp.next', 'Next track')}" title="${t('musapp.next', 'Next track')}">
          <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-skip-forward"/></svg>
        </button>
        <button type="button" class="mus-icon-btn mus-mini-close" data-mini-act="stop" aria-label="${t('musapp.stop', 'Stop playback')}" title="${t('musapp.stop', 'Stop playback')}">×</button>
      </div>
    </div>`;
}

export function initMiniPlayer() {
  if (_mounted) {
    renderMiniPlayer();
    return;
  }
  _mounted = true;
  ensureEl();
  _unsub = KibotoEventBus.on('music:state', (st) => renderMiniPlayer(st));
  renderMiniPlayer();
}

export function _resetMiniPlayerForTesting() {
  if (typeof _unsub === 'function') _unsub();
  _unsub = null;
  _mounted = false;
  document.getElementById(MINI_ID)?.remove();
  document.body.classList.remove('has-music-mini');
}
