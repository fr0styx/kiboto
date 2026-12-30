/** The player's markup: the picture (or cover), the controls and the overlays. */
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { slotMarkup } from './slots.js';

const svg = (body, size = 18, fill = 'none') =>
  raw(
    `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="${fill}" stroke="${fill === 'none' ? 'currentColor' : 'none'}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${body}</svg>`
  );

export const PI = {
  play: (s = 18) => svg('<path d="M8 5v14l11-7z" fill="currentColor"/>', s, 'currentColor'),
  pause: svg('<path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/>', 18, 'currentColor'),
  back: svg(
    '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><text x="12" y="15.5" font-size="8.5" font-family="sans-serif" font-weight="bold" fill="currentColor" text-anchor="middle" stroke="none">10</text>'
  ),
  fwd: svg(
    '<path d="M21 12a9 9 0 1 1-9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><text x="12" y="15.5" font-size="8.5" font-family="sans-serif" font-weight="bold" fill="currentColor" text-anchor="middle" stroke="none">10</text>'
  ),
  vol: svg('<path d="M11 5 6 9H2v6h4l5 4V5z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/>'),
  muted: svg('<path d="M11 5 6 9H2v6h4l5 4V5z"/><path d="m22 9-6 6M16 9l6 6"/>'),
  cc: svg('<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M10 10.5a2 2 0 1 0 0 3M17 10.5a2 2 0 1 0 0 3"/>'),
  audio: svg(
    '<path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1v-6h3zM3 19a2 2 0 0 0 2 2h1v-6H3z"/>'
  ),
  quality: svg('<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>'),
  loop: svg(
    '<path d="m17 2 4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="m7 22-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/>',
    16
  ),
  info: svg('<circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/>', 16),
  pip: svg('<rect width="18" height="14" x="3" y="5" rx="2"/><rect width="7" height="5" x="12" y="12" rx="1"/>', 16),
  fs: svg(
    '<path d="M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3m0 18h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2h3"/>',
    16
  ),
  fsExit: svg(
    '<path d="M8 3v3a2 2 0 0 1-2 2H3m18 0h-3a2 2 0 0 1-2-2V3m0 18v-3a2 2 0 0 1 2-2h3M3 16h3a2 2 0 0 1 2 2v3"/>',
    16
  ),
  prev: svg('<path d="M19 20 9 12l10-8v16zM5 19V5"/>', 16),
  next: svg('<path d="m5 4 10 8-10 8V4zM19 5v14"/>', 16),
  note: svg('<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>', 56),
  download: svg('<path d="M12 3v12M7 10l5 5 5-5"/><path d="M4 21h16"/>', 16),
  cast: svg(
    '<path d="M2 8V6a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-6"/><path d="M2 12a9 9 0 0 1 8 8M2 16a5 5 0 0 1 4 4"/><path d="M2 20h.01"/>',
    16
  ),
  // the browser's own pickers (cast-pickers.js): AirPlay's screen and triangle, and a screen being sent to
  airplay: svg(
    '<path d="M5 17H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-1"/><path d="m12 15 5 6H7z"/>',
    16
  ),
  remote: svg(
    '<path d="M13 3H4a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-3"/><path d="M8 21h8M12 17v4"/><path d="m17 8 5-5M17 3h5v5"/>',
    16
  ),
  chapters: svg('<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>', 16),
  aspect: svg('<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M7 9H5v2M17 15h2v-2"/>', 16),
};

export const btn = (id, cls, label, icon, extra = '') =>
  html`<button type="button" class="${cls}" id="${id}" title="${label}" aria-label="${label}" ${raw(extra)}>${icon}</button>`;

function scrub() {
  return html`<div class="quicklook-video-scrub-container" id="ql-video-scrub-container" role="slider" tabindex="0"
      aria-label="${t('player.position', 'Position')}" data-i18n-aria-label="player.position" aria-valuemin="0" aria-valuemax="0" aria-valuenow="0" aria-valuetext="0:00">
      <div class="quicklook-video-scrub-track" id="ql-video-scrub-track">
        <div class="quicklook-video-buffer-bar" id="ql-video-buffer-bar"></div>
        <div class="quicklook-video-progress-bar" id="ql-video-progress-bar"></div>
        <div class="kbp-marks" aria-hidden="true"></div>
        <div class="quicklook-video-scrub-thumb" id="ql-video-scrub-thumb"></div>
      </div>
      <div class="kbp-preview" aria-hidden="true" hidden></div>
      <div class="quicklook-video-time-tooltip" id="ql-video-time-tooltip">0:00</div>
    </div>`;
}

function leftControls(video) {
  const playLabel = `${t('video.play', 'Play')} (Space / K)`;
  return html`<div class="quicklook-video-ctrl-group">
      ${video ? '' : btn('kbp-prev', 'quicklook-vctrl-btn', t('player.prev_track', 'Previous'), PI.prev)}
      <button type="button" class="quicklook-vctrl-btn" id="ql-video-play-btn" title="${playLabel}" aria-label="${playLabel}">
        <span class="ql-icon-play">${PI.play()}</span><span class="ql-icon-pause" hidden>${PI.pause}</span>
      </button>
      ${video ? '' : btn('kbp-next', 'quicklook-vctrl-btn', t('player.next_track', 'Next'), PI.next)}
      ${btn('ql-video-skip-back', 'quicklook-vctrl-btn', `${t('video.skip_back', 'Rewind 10s')} (J / ←)`, PI.back)}
      ${btn('ql-video-skip-forward', 'quicklook-vctrl-btn', `${t('video.skip_forward', 'Forward 10s')} (L / →)`, PI.fwd)}
      <div class="quicklook-video-vol-container">
        <button type="button" class="quicklook-vctrl-btn" id="ql-video-vol-btn" title="${t('video.mute', 'Mute')} (M)" aria-label="${t('video.mute', 'Mute')} (M)">
          <span class="kbp-ic-vol">${PI.vol}</span><span class="kbp-ic-muted" hidden>${PI.muted}</span>
        </button>
        <input type="range" class="quicklook-video-vol-slider" id="ql-video-vol-slider" min="0" max="1" step="0.05" value="1" aria-label="${t('player.volume', 'Volume')}" data-i18n-aria-label="player.volume">
      </div>
      <span class="quicklook-video-time" id="ql-video-time">0:00 / 0:00</span>
    </div>`;
}

function rightControls(video, pip) {
  const menu = 'aria-haspopup="menu" aria-expanded="false" hidden';
  return html`<div class="quicklook-video-ctrl-group">
      ${raw(slotMarkup())}
      ${video ? btn('kbp-chapters-btn', 'quicklook-vctrl-btn', t('player.chapters', 'Chapters'), PI.chapters, menu) : ''}
      ${video ? btn('kbp-cc-btn', 'quicklook-vctrl-btn', `${t('video.subtitles', 'Subtitles')} (C)`, PI.cc, menu) : ''}
      ${btn('kbp-audio-btn', 'quicklook-vctrl-btn', t('player.audio', 'Sound track'), PI.audio, menu)}
      ${video ? btn('kbp-quality-btn', 'quicklook-vctrl-btn', t('player.quality', 'Quality'), PI.quality, menu) : ''}
      ${video ? btn('kbp-aspect-btn', 'quicklook-vctrl-btn', t('player.aspect_fill', 'Fill screen'), PI.aspect, 'aria-pressed="false"') : ''}
      <button type="button" class="quicklook-vctrl-pill" id="ql-video-speed-btn" title="${t('video.speed', 'Playback speed')}" data-i18n-title="video.speed" aria-label="${t('video.speed', 'Playback speed')}" data-i18n-aria-label="video.speed">1x</button>
      ${btn('ql-video-loop-btn', 'quicklook-vctrl-btn', t('video.loop', 'Loop'), PI.loop, 'aria-pressed="false"')}
      ${btn('kbp-info-btn', 'quicklook-vctrl-btn', `${t('player.details', 'Details')} (I)`, PI.info, 'aria-expanded="false" aria-controls="kbp-info"')}
      ${video && pip ? btn('ql-video-pip-btn', 'quicklook-vctrl-btn', `${t('video.pip', 'Picture in picture')} (P)`, PI.pip) : ''}
      ${video ? btn('ql-video-fs-btn', 'quicklook-vctrl-btn', `${t('video.fullscreen', 'Fullscreen')} (F)`, PI.fs) : ''}
    </div>`;
}

export function hud(video, pip) {
  return html`<div class="quicklook-video-hud" id="quicklook-video-hud">
      ${scrub()}
      <div class="quicklook-video-controls-row">${leftControls(video)}${rightControls(video, pip)}</div>
    </div>`;
}

function overlays() {
  return html`<div class="quicklook-video-badge" id="ql-video-badge" aria-hidden="true"></div>
    <div class="kbp-seek-pill" id="kbp-seek-pill" aria-hidden="true" hidden></div>
    <div class="kbp-status" hidden></div>
    <div class="kbp-sr" role="status" aria-live="polite" aria-atomic="true"></div>
    <button type="button" class="kbp-skip" hidden>${t('player.skip_intro', 'Skip intro')}</button>
    <div class="kbp-card kbp-resume" role="group" aria-label="${t('player.resume_title', 'Continue watching?')}" data-i18n-aria-label="player.resume_title" hidden></div>
    <div class="kbp-card kbp-next" role="group" aria-label="${t('player.up_next', 'Up next')}" data-i18n-aria-label="player.up_next" hidden></div>
    <div class="kbp-info" id="kbp-info" hidden></div>`;
}

export function videoMarkup(pip) {
  const play = t('video.play', 'Play');
  return html`<div class="quicklook-video-container kbp-player" id="quicklook-video-container" tabindex="0" data-kind="video">
      <div class="kbp-backdrop" aria-hidden="true"></div>
      <video class="quicklook-video-element" id="quicklook-video-player" playsinline preload="metadata"></video>
      <button type="button" class="quicklook-video-center-btn" id="ql-video-center-btn" aria-label="${play}">${PI.play(34)}</button>
      ${overlays()}
      ${hud(true, pip)}
    </div>`;
}

export function audioMarkup() {
  return html`<div class="quicklook-video-container kbp-player kbp-audio" id="quicklook-video-container" tabindex="0" data-kind="audio">
      <div class="kbp-backdrop" aria-hidden="true"></div>
      <div class="kbp-audio-main">
        <div class="kbp-cover"><span class="kbp-cover-icon">${PI.note}</span></div>
        <div class="kbp-audio-text">
          <div class="kbp-audio-title"></div>
          <div class="kbp-audio-sub"></div>
        </div>
        <audio class="quicklook-audio" id="quicklook-audio-player" preload="metadata"></audio>
        <ol class="kbp-playlist" aria-label="${t('player.playlist', 'In this folder')}" data-i18n-aria-label="player.playlist"></ol>
      </div>
      ${overlays()}
      ${hud(false, false)}
    </div>`;
}

export function resumeCard(timeText) {
  return html`<div class="kbp-card-title">${t('player.resume_title', 'Continue watching?')}</div>
    <div class="kbp-card-actions">
      <button type="button" class="btn-pill-toggle kbp-primary" data-act="resume">${t('player.resume_from', 'Resume from {time}', { time: timeText })}</button>
      <button type="button" class="btn-pill-toggle" data-act="restart">${t('player.start_over', 'Start over')}</button>
    </div>`;
}

export function nextCard(name, seconds) {
  return html`<div class="kbp-card-title">${t('player.up_next', 'Up next')}</div>
    <div class="kbp-card-name">${name}</div>
    <div class="kbp-card-count" aria-live="off">${t('player.next_in', 'Plays in {n} s', { n: seconds })}</div>
    <div class="kbp-card-actions">
      <button type="button" class="btn-pill-toggle kbp-primary" data-act="now">${t('player.play_now', 'Play now')}</button>
      <button type="button" class="btn-pill-toggle" data-act="cancel">${t('common.cancel', 'Cancel')}</button>
    </div>`;
}

export function unplayable(title, why, todo, retry) {
  return html`<div class="quicklook-unplayable" role="alert">
      <div class="quicklook-unplayable-title">${title}</div>
      ${why.map((w) => html`<div class="quicklook-unplayable-text">${w}</div>`)}
      <div class="quicklook-unplayable-text">${todo}</div>
      <div class="kbp-card-actions">
        ${retry ? html`<button type="button" class="btn-pill-toggle" id="kbp-retry">${t('player.try_again', 'Try again')}</button>` : ''}
        <button type="button" class="btn-pill-toggle" id="ql-unplayable-download">${PI.download} ${t('preview.download', 'Download')}</button>
      </div>
    </div>`;
}
