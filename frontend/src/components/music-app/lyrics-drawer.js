/**
 * Lyrics & Queue drawer for the first-party Music app.
 *
 * - Synced LRC lyrics with live active-line highlighting and click-to-seek
 * - Plain lyrics fallback & instrumental / enable-online-extras states
 * - Interactive Queue drawer (click to play, move up/down, remove, clear)
 * - ReplayGain loudness normalization selector (Off / Track / Album)
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import {
  clearQueue,
  coverArtUrl,
  moveInQueue,
  playQueuePosition,
  removeFromQueue,
  seek,
  setReplayGainMode,
} from './audio-engine.js';

/** @type {Map<string, any>} */
const _lyricsCache = new Map();

export function formatTime(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${String(rem).padStart(2, '0')}`;
}

/** Find the active LRC line index for `currentTimeSec`, or -1 before the first timestamp. */
export function activeLyricIndex(synced, currentTimeSec) {
  if (!Array.isArray(synced) || !synced.length) return -1;
  const ms = (Number(currentTimeSec) || 0) * 1000;
  let active = -1;
  for (let i = 0; i < synced.length; i++) {
    if (ms >= (synced[i].start_ms || 0)) active = i;
    else break;
  }
  return active;
}

export async function fetchLyrics(trackId) {
  if (!trackId) return null;
  if (_lyricsCache.has(trackId)) return _lyricsCache.get(trackId);
  try {
    const data = await api.get(`/api/music/track/${encodeURIComponent(trackId)}/lyrics`);
    if (data && data.extras_enabled !== false) _lyricsCache.set(trackId, data);
    return data;
  } catch {
    return { available: false, extras_enabled: false, instrumental: false, synced: [], plain: '' };
  }
}

export function clearLyricsCache() {
  _lyricsCache.clear();
}

export function lyricsBodyHtml(track, lyricsData, currentTime, loading) {
  if (!track) {
    return html`<div class="mus-drawer-empty">${t('musapp.lyrics_idle', 'Play a track to see lyrics.')}</div>`;
  }
  if (loading) {
    return html`<div class="mus-drawer-empty">${t('musapp.lyrics_loading', 'Looking up lyrics…')}</div>`;
  }
  if (!lyricsData || !lyricsData.available) {
    if (lyricsData && !lyricsData.extras_enabled) {
      return html`<div class="mus-drawer-empty">
        <p>${t('musapp.lyrics_extras_off', 'Online lyrics are off for your account.')}</p>
        <button type="button" class="btn-pill-toggle is-small" data-mus-act="open-settings">${t('musapp.open_music_settings', 'Open Music settings')}</button>
      </div>`;
    }
    return html`<div class="mus-drawer-empty">${t('musapp.lyrics_none', 'No lyrics found for this track.')}</div>`;
  }
  if (lyricsData.instrumental) {
    return html`<div class="mus-drawer-empty">${t('musapp.lyrics_instrumental', 'Instrumental track')}</div>`;
  }
  if (Array.isArray(lyricsData.synced) && lyricsData.synced.length > 0) {
    const active = activeLyricIndex(lyricsData.synced, currentTime);
    return html`<div class="mus-lrc-list" role="list" aria-label="${t('musapp.synced_lyrics', 'Synced lyrics')}">
      ${lyricsData.synced.map((line, i) => {
        const cls = i === active ? 'mus-lrc-line is-active' : i < active ? 'mus-lrc-line is-past' : 'mus-lrc-line';
        const sec = (line.start_ms || 0) / 1000;
        return html`<button type="button" class="${cls}" data-lrc-idx="${i}" data-lrc-sec="${sec}" title="${t('musapp.seek_to_line', 'Jump to {time}', { time: formatTime(sec) })}">
          ${line.text || '···'}
        </button>`;
      })}
    </div>`;
  }
  return html`<pre class="mus-plain-lyrics">${lyricsData.plain || ''}</pre>`;
}

export function queueBodyHtml(st) {
  const queue = st.queue || [];
  const rgMode = st.replayGainMode || 'off';
  const rgBadge =
    rgMode === 'off'
      ? t('musapp.rg_off', 'Off')
      : st.replayGainDb
        ? `${st.replayGainDb > 0 ? '+' : ''}${st.replayGainDb} dB`
        : t('musapp.rg_unity', '0 dB');

  const rgSection = html`<div class="mus-rg-box">
    <div class="mus-rg-head">
      <span class="mus-rg-title">${t('musapp.replaygain', 'ReplayGain loudness')}</span>
      <span class="mus-pill">${rgBadge}</span>
    </div>
    <div class="mus-rg-modes" role="radiogroup" aria-label="${t('musapp.replaygain', 'ReplayGain loudness')}">
      ${[
        ['off', t('musapp.rg_off', 'Off')],
        ['track', t('musapp.rg_track', 'Track')],
        ['album', t('musapp.rg_album', 'Album')],
      ].map(
        ([mode, label]) =>
          html`<button type="button" class="btn-pill-toggle is-small ${rgMode === mode ? 'is-primary' : ''}" role="radio" aria-checked="${rgMode === mode ? 'true' : 'false'}" data-rg-mode="${mode}">${label}</button>`
      )}
    </div>
  </div>`;

  if (!queue.length) {
    return html`${rgSection}<div class="mus-drawer-empty">${t('musapp.queue_empty', 'Queue is empty.')}</div>`;
  }

  return html`${rgSection}
    <div class="mus-queue-head">
      <span>${t('musapp.queue_count', '{count, plural, one {# track in queue} other {# tracks in queue}}', { count: queue.length })}</span>
      <button type="button" class="btn-pill-toggle is-small is-ghost" data-q-clear="1">${t('musapp.clear_queue', 'Clear')}</button>
    </div>
    <ul class="mus-queue-list" role="list">
      ${queue.map((tr, i) => {
        const isCurrent = i === st.queueIndex;
        const cov = coverArtUrl(tr.cover_id, 64);
        const isFirst = i === 0;
        const isLast = i === queue.length - 1;
        return html`<li class="mus-q-row ${isCurrent ? 'is-current' : ''}">
          <button type="button" class="mus-q-main" data-q-play="${i}">
            ${
              cov
                ? html`<img class="mus-q-thumb" src="${cov}" alt="" decoding="async" loading="lazy" />`
                : html`<span class="mus-q-thumb mus-art-fallback" aria-hidden="true"><svg class="zi"><use href="/zi-sprite.svg#zi-music"/></svg></span>`
            }
            <span class="mus-q-meta">
              <span class="mus-q-title">${tr.title}</span>
              <span class="mus-q-sub">${tr.artist} · ${formatTime(tr.duration)}</span>
            </span>
          </button>
          <div class="mus-q-actions">
            <button type="button" class="mus-icon-btn" data-q-up="${i}" ${isFirst ? 'disabled' : ''} title="${isFirst ? t('musapp.already_top', 'Already first in queue') : t('musapp.move_up', 'Move up')}" aria-label="${t('musapp.move_up', 'Move up')}">↑</button>
            <button type="button" class="mus-icon-btn" data-q-down="${i}" ${isLast ? 'disabled' : ''} title="${isLast ? t('musapp.already_bottom', 'Already last in queue') : t('musapp.move_down', 'Move down')}" aria-label="${t('musapp.move_down', 'Move down')}">↓</button>
            <button type="button" class="mus-icon-btn" data-q-del="${i}" title="${t('musapp.remove_from_queue', 'Remove from queue')}" aria-label="${t('musapp.remove_from_queue', 'Remove from queue')}">×</button>
          </div>
        </li>`;
      })}
    </ul>`;
}

/** Update only active-line highlight in synced lyrics without re-rendering the whole drawer. */
export function syncActiveLyricDom(container, synced, currentTime) {
  if (!container || !Array.isArray(synced) || !synced.length) return;
  const active = activeLyricIndex(synced, currentTime);
  const lines = container.querySelectorAll('.mus-lrc-line');
  /** @type {Element | null} */
  let activeEl = null;
  lines.forEach((btn, i) => {
    const isAct = i === active;
    btn.classList.toggle('is-active', isAct);
    btn.classList.toggle('is-past', i < active);
    if (isAct) activeEl = btn;
  });
  if (activeEl && typeof activeEl.scrollIntoView === 'function') {
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
    activeEl.scrollIntoView({ block: 'center', behavior: reduced ? 'auto' : 'smooth' });
  }
}

/** Bind delegated clicks inside the Lyrics & Queue drawer body. */
export function handleDrawerClick(target) {
  const lrc = target.closest('[data-lrc-sec]');
  if (lrc) {
    seek(Number(lrc.getAttribute('data-lrc-sec')) || 0);
    return true;
  }
  const rg = target.closest('[data-rg-mode]');
  if (rg) {
    setReplayGainMode(rg.getAttribute('data-rg-mode'));
    return true;
  }
  const qPlay = target.closest('[data-q-play]');
  if (qPlay) {
    playQueuePosition(Number(qPlay.getAttribute('data-q-play')));
    return true;
  }
  const qUp = target.closest('[data-q-up]');
  if (qUp && !qUp.disabled) {
    const i = Number(qUp.getAttribute('data-q-up'));
    moveInQueue(i, i - 1);
    return true;
  }
  const qDown = target.closest('[data-q-down]');
  if (qDown && !qDown.disabled) {
    const i = Number(qDown.getAttribute('data-q-down'));
    moveInQueue(i, i + 1);
    return true;
  }
  const qDel = target.closest('[data-q-del]');
  if (qDel) {
    removeFromQueue(Number(qDel.getAttribute('data-q-del')));
    return true;
  }
  if (target.closest('[data-q-clear]')) {
    clearQueue();
    return true;
  }
  return false;
}
