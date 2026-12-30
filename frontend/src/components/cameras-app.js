// Cameras (mkt-n): the catalog's Frigate app's cameras in a window of their own. Live shows each
// camera's newest picture, asked again every few seconds while the window is in view; Seen lately lists
// the people and cars Frigate found, with their pictures. Everything comes through Kiboto
// (backend/api/cameras.py), which checks who asks, camera by camera: administrators see every camera,
// anyone else the cameras picked for them in this window's Settings (none by default). Alerts of what
// Frigate sees are Settings › Notifications, and reach only people who may see that camera.
import { api, signedUrl } from '../api.js';
import { isSwrSame, readSwr, writeSwr } from '../app-swr.js';
import { setStateHooks, applyPendingAppState } from './dock/app-state-registry.js';
import { makeDraggable, bringToFront } from './dock.js';
import { KibotoEventBus } from '../event-bus.js';
import { escapeHtml } from '../utils.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { serverSaid } from '../server-text.js';
import { formatDateTime, formatTime } from '../format.js';
import { attachFilterChipBar } from '../ui/mobile-primitives.js';
import '../styles/cameras-lazy.css';
// this window's words, before anything of it draws (frontend/scripts/locale-parts.mjs)
await loadTexts('cams');

const WIN_ID = 'cameras-window';
// a video camera (the Cameras boards), from the sprite that loads on use: the shield was Security's
const CAMS_ICON = '/zi-sprite.svg#zi-video';
const DOCK_ID = 'cameras';
export const LIVE_EVERY_MS = 3000;
const LIVE_URL_SECS = 120; // a live picture's address is used at once
export const LAYOUTS = /** @type {const} */ (['auto', '1x1', '2x2', '3x3']);
const LAYOUT_KEY = 'kiboto_cams_layout';

/** Reads persisted multi-view grid layout from localStorage. */
export function readLayout() {
  try {
    const raw = window.localStorage?.getItem(LAYOUT_KEY) || 'auto';
    return LAYOUTS.includes(/** @type {any} */ (raw)) ? raw : 'auto';
  } catch {
    return 'auto';
  }
}

/** Persists multi-view grid layout to localStorage. */
export function saveLayout(layout) {
  const clean = LAYOUTS.includes(/** @type {any} */ (layout)) ? layout : 'auto';
  try {
    window.localStorage?.setItem(LAYOUT_KEY, clean);
  } catch {
    // storage unavailable
  }
  return clean;
}

const view = {
  tab: 'live',
  label: '',
  camera: '',
  day: '',
  layout: readLayout(),
  streamMode: /** @type {'snapshot' | 'live'} */ ('snapshot'),
  liveFallback: false,
  snooze: /** @type {Record<string, number>} */ ({}),
  snoozeMenuCam: '',
  admin: false,
  cameras: /** @type {string[]} */ ([]),
  events: /** @type {any[]} */ ([]),
  timer: 0,
  n: 0,
  seq: 0,
  refreshSeq: 0,
};
/** @type {Map<string, RTCPeerConnection>} */
const _peers = new Map();
/** @type {any} */
let _lastState = null;
/** @type {HTMLElement | null} */
let _fsReturnFocus = null;
/** @type {HTMLElement | null} */
let _evReturnFocus = null;

/** A camera's name as people read it: Frigate's names use _ for spaces. */
export function cameraName(name) {
  const s = String(name || '').replace(/[_-]+/g, ' ');
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** What Frigate found, in a word. */
export function labelText(label) {
  if (label === 'person') return t('cams.person', 'A person');
  if (label === 'car') return t('cams.car', 'A car');
  if (label === 'dog') return t('cams.dog', 'A dog');
  if (label === 'cat') return t('cams.cat', 'A cat');
  if (label === 'bicycle') return t('cams.bicycle', 'A bicycle');
  if (label === 'motorcycle') return t('cams.motorcycle', 'A motorcycle');
  if (label === 'bird') return t('cams.bird', 'A bird');
  return String(label || '');
}

/** The live picture's address: signed for a short time, new each round so the browser asks again. */
export function liveUrl(camera, n, height = 360) {
  return signedUrl(`/api/cameras/live/${encodeURIComponent(camera)}?h=${height}&n=${n}`, LIVE_URL_SECS);
}

/** The line shown instead of pictures, or '' when there are cameras to show. */
export function stateLine(state) {
  if (!state?.installed)
    return t('cams.not_installed', 'Frigate is not installed. An administrator installs it from Apps.');
  if (!state.running) return t('cams.not_running', 'Frigate is not running. An administrator starts it in Apps.');
  if (state.problem) return state.problem;
  if (!(state.cameras || []).length)
    return t('cams.none', 'Frigate has no cameras yet. Add them in Frigate’s own settings.');
  return '';
}

/** Short snooze status text for a camera, or "" when not snoozed. */
export function snoozeLabel(untilTs) {
  const ts = Number(untilTs || 0);
  if (!Number.isFinite(ts) || ts * 1000 <= Date.now()) return '';
  const hhmm = formatTime(ts, { hour: '2-digit', minute: '2-digit' }, '');
  return t('cams.snoozed_until', 'Snoozed until {time}', { time: hhmm });
}

/** Toolbar above the live grid: stream mode toggle + multi-view grid layout switcher. */
export function liveToolbarHtml(layout = view.layout, streamMode = view.streamMode, liveFallback = view.liveFallback) {
  const layoutLabels = {
    auto: t('cams.layout_auto', 'Auto'),
    '1x1': '1×1',
    '2x2': '2×2',
    '3x3': '3×3',
  };
  const modeBtns = `<div class="cams-seg" role="group" aria-label="${escapeHtml(t('cams.stream_mode', 'Stream mode'))}">
    <button type="button" class="btn-pill-toggle is-small" data-cams-stream="snapshot" aria-pressed="${streamMode !== 'live'}">${escapeHtml(t('cams.mode_snapshots', 'Snapshots'))}</button>
    <button type="button" class="btn-pill-toggle is-small" data-cams-stream="live" aria-pressed="${streamMode === 'live'}">${escapeHtml(t('cams.mode_live', 'Live stream'))}</button>
  </div>`;
  const layoutBtns = `<div class="cams-seg" role="group" aria-label="${escapeHtml(t('cams.grid_layout', 'Grid layout'))}">
    ${LAYOUTS.map(
      (id) =>
        `<button type="button" class="btn-pill-toggle is-small" data-cams-layout="${id}" aria-pressed="${layout === id}">${escapeHtml(layoutLabels[id])}</button>`
    ).join('')}
  </div>`;
  const fallbackBadge = liveFallback
    ? `<span class="cams-live-note" role="status">${escapeHtml(t('cams.live_fallback', 'Live stream unavailable — showing snapshots'))}</span>`
    : '';
  return `<div class="cams-live-bar">${modeBtns}${fallbackBadge}${layoutBtns}</div>`;
}

/** The live grid: one picture (or live WebRTC video) per camera, layout switcher, and per-camera alert snooze. */
export function liveHtml(cameras, n, opts = {}) {
  const layout = opts.layout || view.layout || 'auto';
  const streamMode = opts.streamMode || view.streamMode || 'snapshot';
  const liveFallback = Boolean(opts.liveFallback ?? view.liveFallback);
  const snoozeMap = opts.snooze || view.snooze || {};
  const openSnoozeCam = opts.snoozeMenuCam ?? view.snoozeMenuCam ?? '';
  const gridCls = layout === 'auto' ? 'cams-grid' : `cams-grid cams-grid--${escapeHtml(layout)}`;
  const toolbar = liveToolbarHtml(layout, streamMode, liveFallback);
  const items = cameras
    .map((c) => {
      const name = escapeHtml(cameraName(c));
      const closeLabel = escapeHtml(t('preview.restore', 'Exit fullscreen'));
      const snoozeUntil = snoozeMap[c] || 0;
      const snoozedTxt = snoozeLabel(snoozeUntil);
      const snoozeOpen = openSnoozeCam === c;
      const snoozeBtnLabel = escapeHtml(
        snoozedTxt
          ? t('cams.snooze_manage', 'Alert snooze for {name}: {state}', { name: cameraName(c), state: snoozedTxt })
          : t('cams.snooze_btn', 'Snooze alerts for {name}', { name: cameraName(c) })
      );
      const snoozeMenu = snoozeOpen
        ? `<div class="cams-snooze-menu" role="menu" aria-label="${escapeHtml(t('cams.snooze_title', 'Snooze camera alerts'))}">
            <button type="button" class="cams-snooze-opt" role="menuitem" data-cams-snooze-cam="${escapeHtml(c)}" data-cams-snooze-dur="30m">${escapeHtml(t('cams.snooze_30m', '30 minutes'))}</button>
            <button type="button" class="cams-snooze-opt" role="menuitem" data-cams-snooze-cam="${escapeHtml(c)}" data-cams-snooze-dur="2h">${escapeHtml(t('cams.snooze_2h', '2 hours'))}</button>
            <button type="button" class="cams-snooze-opt" role="menuitem" data-cams-snooze-cam="${escapeHtml(c)}" data-cams-snooze-dur="tomorrow">${escapeHtml(t('cams.snooze_tomorrow', 'Until tomorrow'))}</button>
            ${snoozedTxt ? `<button type="button" class="cams-snooze-opt is-resume" role="menuitem" data-cams-snooze-cam="${escapeHtml(c)}" data-cams-snooze-dur="off">${escapeHtml(t('cams.snooze_off', 'Resume alerts'))}</button>` : ''}
          </div>`
        : '';
      return `<li class="cams-tile" data-cams-cam="${escapeHtml(c)}">
        <div class="cams-fs-bar">
          <span class="cams-fs-title">${name}</span>
          <button type="button" class="cams-fs-close" data-cams-fs-close aria-label="${closeLabel}" title="${closeLabel}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-x" /></svg></button>
        </div>
        <button type="button" class="cams-pic" data-cams-big aria-label="${escapeHtml(t('cams.bigger', 'Show {name} bigger', { name: cameraName(c) }))}">
          <img alt="${name}" src="${escapeHtml(liveUrl(c, n))}" decoding="async" />
        </button>
        <div class="cams-tile-foot">
          <span class="cams-name">${name}</span>
          ${snoozedTxt ? `<span class="cams-snooze-badge">${escapeHtml(snoozedTxt)}</span>` : ''}
          <button type="button" class="cams-snooze-trigger${snoozedTxt ? ' is-active' : ''}" data-cams-snooze-open="${escapeHtml(c)}" aria-expanded="${snoozeOpen}" aria-haspopup="menu" aria-label="${snoozeBtnLabel}" title="${snoozeBtnLabel}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-bell-off" /></svg></button>
        </div>
        ${snoozeMenu}
      </li>`;
    })
    .join('');
  return `${toolbar}<ul class="${gridCls}" role="list">${items}</ul>`;
}

/** When an event began, in the reader's own way of writing dates. */
export function whenText(secs) {
  return secs ? formatDateTime(Number(secs), undefined, '') : '';
}

/** Formatted duration between event start and end, or "" when still ongoing or invalid. */
export function formatEventDuration(start, end) {
  const s = Number(start);
  const e = Number(end);
  if (!Number.isFinite(s) || !Number.isFinite(e) || e <= s) return '';
  const total = Math.max(1, Math.round(e - s));
  if (total < 60) return t('cams.duration_s', '{n} s', { n: total });
  const m = Math.floor(total / 60);
  const rem = total % 60;
  return t('cams.duration_ms', '{m}m {s}s', { m, s: rem });
}

/** Signed URL for an event's HD snapshot. */
export function eventSnapshotUrl(eventId) {
  return signedUrl(`/api/cameras/events/${encodeURIComponent(eventId)}/snapshot.jpg`, LIVE_URL_SECS);
}

/** Signed URL for an event's MP4 clip. */
export function eventClipUrl(eventId) {
  return signedUrl(`/api/cameras/events/${encodeURIComponent(eventId)}/clip.mp4`, LIVE_URL_SECS);
}

/** Formats a timestamp (seconds) as YYYY-MM-DD in UTC. */
export function utcDayString(tsSecs) {
  const d = tsSecs ? new Date(Number(tsSecs) * 1000) : new Date();
  if (Number.isNaN(d.getTime())) return '';
  const y = d.getUTCFullYear();
  const m = String(d.getUTCMonth() + 1).padStart(2, '0');
  const day = String(d.getUTCDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

/** Shifts a YYYY-MM-DD day string by deltaDays (-1 / +1). */
export function shiftUtcDay(dayStr, deltaDays) {
  const base = dayStr ? new Date(`${dayStr}T00:00:00Z`) : new Date();
  if (Number.isNaN(base.getTime())) return utcDayString();
  base.setUTCDate(base.getUTCDate() + deltaDays);
  return utcDayString(base.getTime() / 1000);
}

/** 24-hour horizontal scrubbable detection timeline bar with colored event bands. */
export function timelineHtml(events, day = '') {
  const activeDay = day || (events[0]?.start ? utcDayString(events[0].start) : utcDayString());
  const dayStart = Date.parse(`${activeDay}T00:00:00Z`) / 1000;
  const dayEnd = dayStart + 86400;
  const dayEvents = (events || []).filter((e) => {
    const s = Number(e?.start || 0);
    return Number.isFinite(s) && s >= dayStart && s < dayEnd;
  });
  const bands = dayEvents
    .map((e) => {
      const s = Number(e.start);
      const end = Number.isFinite(Number(e.end)) && Number(e.end) > s ? Math.min(Number(e.end), dayEnd) : s + 30;
      const leftPct = Math.max(0, Math.min(99.2, ((s - dayStart) / 86400) * 100));
      const widthPct = Math.max(0.8, Math.min(100 - leftPct, ((end - s) / 86400) * 100));
      const kind = ['person', 'car', 'dog', 'cat', 'bicycle', 'motorcycle', 'bird'].includes(e.label)
        ? e.label
        : 'other';
      const hhmm = formatTime(s, { hour: '2-digit', minute: '2-digit', second: '2-digit' }, '');
      const tip = `${hhmm} · ${labelText(e.label)} · ${cameraName(e.camera)}`;
      return `<button type="button" class="cams-tl-band cams-tl-band--${kind}" data-cams-tl-event="${escapeHtml(e.id)}" data-tl-left="${Math.round(leftPct * 100) / 100}" data-tl-width="${Math.round(widthPct * 100) / 100}" data-tl-tip="${escapeHtml(tip)}" aria-label="${escapeHtml(tip)}" title="${escapeHtml(tip)}"></button>`;
    })
    .join('');
  const legend = `<div class="cams-tl-legend">
    <span class="cams-tl-key cams-tl-key--person">${escapeHtml(t('cams.people', 'People'))}</span>
    <span class="cams-tl-key cams-tl-key--car">${escapeHtml(t('cams.cars', 'Cars'))}</span>
    <span class="cams-tl-key cams-tl-key--pet">${escapeHtml(t('cams.tl_pets', 'Pets'))}</span>
    <span class="cams-tl-key cams-tl-key--other">${escapeHtml(t('cams.tl_other', 'Other'))}</span>
  </div>`;
  return `<section class="cams-timeline" aria-label="${escapeHtml(t('cams.timeline_title', '24-hour detection timeline'))}">
    <div class="cams-tl-head">
      <div class="cams-tl-day-nav">
        <button type="button" class="btn-pill-toggle is-small" data-cams-day-step="-1" aria-label="${escapeHtml(t('cams.prev_day', 'Previous day'))}" title="${escapeHtml(t('cams.prev_day', 'Previous day'))}">‹</button>
        <input type="date" class="cams-day-input" data-cams-day-input value="${escapeHtml(activeDay)}" aria-label="${escapeHtml(t('cams.timeline_day', 'Timeline date'))}" />
        <button type="button" class="btn-pill-toggle is-small" data-cams-day-step="1" aria-label="${escapeHtml(t('cams.next_day', 'Next day'))}" title="${escapeHtml(t('cams.next_day', 'Next day'))}">›</button>
        ${day ? `<button type="button" class="btn-pill-toggle is-small" data-cams-day-clear>${escapeHtml(t('cams.recent', 'Recent'))}</button>` : ''}
      </div>
      ${legend}
    </div>
    <div class="cams-tl-track" data-cams-tl-track>
      <div class="cams-tl-ticks" aria-hidden="true"><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>24:00</span></div>
      <div class="cams-tl-rail">${bands}</div>
    </div>
    <p class="cams-tl-tip" data-cams-tl-tip aria-live="polite">${
      dayEvents.length
        ? escapeHtml(t('cams.tl_hint', 'Hover or click a marker on the timeline to jump to that event.'))
        : escapeHtml(t('cams.tl_empty', 'No detections recorded for this day.'))
    }</p>
  </section>`;
}

/** Seen lately: label chips + camera filter dropdown + 24h scrubbable timeline + clickable event cards. */
export function eventsHtml(events, label, cameras = [], camera = '', day = '') {
  const chip = (value, words) =>
    `<button type="button" class="btn-pill-toggle" data-cams-label="${value}" aria-pressed="${label === value}">${escapeHtml(words)}</button>`;
  const chips = `<div class="cams-chips" role="group" aria-label="${escapeHtml(t('cams.filter', 'Show'))}" data-i18n-aria-label="cams.filter">${chip('', t('cams.all_objects', 'Everything'))}${chip('person', t('cams.people', 'People'))}${chip('car', t('cams.cars', 'Cars'))}${chip('dog', t('cams.dogs', 'Dogs'))}${chip('cat', t('cams.cats', 'Cats'))}${chip('bicycle', t('cams.bicycles', 'Bicycles'))}${chip('motorcycle', t('cams.motorcycles', 'Motorcycles'))}${chip('bird', t('cams.birds', 'Birds'))}</div>`;
  const camOpts = (cameras || [])
    .map(
      (c) => `<option value="${escapeHtml(c)}"${c === camera ? ' selected' : ''}>${escapeHtml(cameraName(c))}</option>`
    )
    .join('');
  const camFilter = (cameras || []).length
    ? `<select class="cams-cam-select" data-cams-cam-filter aria-label="${escapeHtml(t('cams.camera_filter', 'Filter by camera'))}"><option value=""${!camera ? ' selected' : ''}>${escapeHtml(t('cams.all_cameras', 'All cameras'))}</option>${camOpts}</select>`
    : '';
  const bar = `<div class="cams-events-bar">${chips}${camFilter}</div>`;
  const tl = timelineHtml(events, day);
  if (!events.length)
    return `${bar}${tl}<p class="cams-empty">${escapeHtml(t('cams.no_events', 'Nothing seen lately.'))}</p>`;
  const rows = events
    .map((e) => {
      const what = t('cams.seen_on', '{what} on {camera}', { what: labelText(e.label), camera: cameraName(e.camera) });
      const pic = signedUrl(`/api/cameras/events/${encodeURIComponent(e.id)}/thumbnail`);
      const dur = formatEventDuration(e.start, e.end);
      const parts = [
        whenText(e.start),
        dur,
        t('cams.sure', '{n}% sure', { n: Math.round((e.score || 0) * 100) }),
      ].filter(Boolean);
      const zones =
        Array.isArray(e.zones) && e.zones.length
          ? `<span class="cams-zones">${e.zones.map((z) => `<span class="cams-zone-pill">${escapeHtml(cameraName(z))}</span>`).join('')}</span>`
          : '';
      return `<li class="cams-event">
        <button type="button" class="cams-event-btn" data-cams-event="${escapeHtml(e.id)}" aria-label="${escapeHtml(`${what} — ${t('cams.open_event', 'Open event details')}`)}">
          <img class="cams-thumb" alt="" src="${escapeHtml(pic)}" loading="lazy" decoding="async" />
          <span class="cams-ev-words"><span class="cams-ev-what">${escapeHtml(what)}</span>
          <span class="cams-ev-when">${escapeHtml(parts.join(' · '))}</span>${zones}</span>
        </button>
      </li>`;
    })
    .join('');
  return `${bar}${tl}<ul class="cams-events" role="list">${rows}</ul>`;
}

/** Accessible event detail modal showing HD snapshot, inline video clip player, and download links. */
export function eventModalHtml(ev) {
  const what = t('cams.seen_on', '{what} on {camera}', { what: labelText(ev.label), camera: cameraName(ev.camera) });
  const dur = formatEventDuration(ev.start, ev.end);
  const metaParts = [
    whenText(ev.start),
    dur,
    t('cams.sure', '{n}% sure', { n: Math.round((ev.score || 0) * 100) }),
  ].filter(Boolean);
  const zones =
    Array.isArray(ev.zones) && ev.zones.length
      ? `<div class="cams-zones">${ev.zones.map((z) => `<span class="cams-zone-pill">${escapeHtml(cameraName(z))}</span>`).join('')}</div>`
      : '';
  const snapUrl = eventSnapshotUrl(ev.id);
  const clipUrl = eventClipUrl(ev.id);
  const closeLabel = t('diagnostics.close_btn', 'Close');
  return `<div class="cams-ev-modal-back" data-cams-ev-back>
    <div class="cams-ev-modal" role="dialog" aria-modal="true" aria-labelledby="cams-ev-modal-title" tabindex="-1">
      <div class="cams-ev-modal-head">
        <div class="cams-ev-modal-heading">
          <h3 class="cams-h" id="cams-ev-modal-title">${escapeHtml(what)}</h3>
          <p class="cams-ev-when">${escapeHtml(metaParts.join(' · '))}</p>
          ${zones}
        </div>
        <button type="button" class="cams-ev-close" data-cams-ev-close aria-label="${escapeHtml(closeLabel)}" title="${escapeHtml(closeLabel)}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-x" /></svg></button>
      </div>
      <div class="cams-ev-media">
        <figure class="cams-ev-figure">
          <figcaption class="cams-note">${escapeHtml(t('cams.clip', 'Video clip'))}</figcaption>
          <video class="cams-ev-video" controls playsinline preload="metadata" poster="${escapeHtml(snapUrl)}" src="${escapeHtml(clipUrl)}"></video>
          <p class="cams-note cams-ev-noclip" data-cams-ev-noclip hidden>${escapeHtml(t('cams.no_clip', 'No video clip is available for this event.'))}</p>
        </figure>
        <figure class="cams-ev-figure">
          <figcaption class="cams-note">${escapeHtml(t('cams.snapshot', 'Snapshot'))}</figcaption>
          <img class="cams-ev-snapshot" alt="${escapeHtml(what)}" src="${escapeHtml(snapUrl)}" decoding="async" />
        </figure>
      </div>
      <div class="cams-ev-actions">
        <a class="btn-pill-toggle is-primary" href="${escapeHtml(clipUrl)}" download="${escapeHtml(`${ev.id}.mp4`)}">${escapeHtml(t('cams.download_clip', 'Download clip'))}</a>
        <a class="btn-pill-toggle" href="${escapeHtml(snapUrl)}" download="${escapeHtml(`${ev.id}.jpg`)}">${escapeHtml(t('cams.download_snapshot', 'Download snapshot'))}</a>
      </div>
    </div>
  </div>`;
}

/** Settings (administrators): who sees each camera, and where the alerts are set. */
export function settingsHtml(cameras, people) {
  const others = people.filter((p) => !p.admin);
  const box = (cam, p) => {
    const name = p.display_name || p.username;
    const kid = p.kid_or_guest
      ? ` <span class="cams-note">${escapeHtml(t('cams.kid_guest', '(kid or guest)'))}</span>`
      : '';
    return `<li><label class="cams-person"><input type="checkbox" data-cams-pick="${escapeHtml(cam)}" value="${escapeHtml(p.username)}" ${(p.cameras || []).includes(cam) ? 'checked' : ''} />
      <span>${escapeHtml(name)}${kid}</span></label></li>`;
  };
  const groups = cameras
    .map(
      (cam) => `<fieldset class="cams-cam-set"><legend class="cams-h">${escapeHtml(cameraName(cam))}</legend>
      ${others.length ? `<ul class="cams-people" role="list">${others.map((p) => box(cam, p)).join('')}</ul>` : `<p class="cams-note">${escapeHtml(t('cams.nobody_else', 'Nobody else to pick yet.'))}</p>`}
    </fieldset>`
    )
    .join('');
  return `<section class="cams-set">
    <h3 class="cams-h">${escapeHtml(t('cams.who', 'Who sees each camera'))}</h3>
    <p class="cams-note">${escapeHtml(t('cams.who_help', 'Administrators see every camera. Anyone else sees only the cameras you pick for them here, and gets alerts only from those.'))}</p>
    ${groups || `<p class="cams-note">${escapeHtml(t('cams.none', 'Frigate has no cameras yet. Add them in Frigate’s own settings.'))}</p>`}
    ${groups ? `<button type="button" class="btn-pill-toggle is-primary" data-cams-save>${escapeHtml(t('cams.save', 'Save who sees them'))}</button>` : ''}
    <p class="cams-note" role="status" aria-live="polite" data-cams-said></p>
    <h3 class="cams-h">${escapeHtml(t('cams.alerts', 'Camera alerts'))}</h3>
    <p class="cams-note">${escapeHtml(t('cams.alerts_help', 'Alerts of what Frigate sees are off until you turn them on in Settings › Notifications. What Frigate records and looks for is set in Frigate itself.'))}</p>
    <button type="button" class="btn-pill-toggle" data-cams-alerts>${escapeHtml(t('cams.alerts_open', 'Open camera alerts'))}</button>
  </section>`;
}

/** The picks the boxes say: {camera: [people]}. */
export function picksFrom(root) {
  /** @type {Record<string, string[]>} */
  const out = {};
  root.querySelectorAll('[data-cams-pick]').forEach((el) => {
    const c = /** @type {HTMLInputElement} */ (el);
    const cam = c.dataset.camsPick || '';
    out[cam] = out[cam] || [];
    if (c.checked) out[cam].push(c.value);
  });
  return out;
}

const failed = (err) => {
  const e = /** @type {any} */ (err);
  return serverSaid(e?.body, e instanceof Error ? e.message : String(e));
};

function body() {
  return /** @type {HTMLElement | null} */ (document.querySelector(`#${WIN_ID} [data-cams-body]`));
}

function shown(win) {
  return !!win && win.classList.contains('open') && !win.classList.contains('window-minimized') && !document.hidden;
}

/** One round of the live view: every picture asks again (skipped while the window is out of view). */
export function liveRound() {
  const win = document.getElementById(WIN_ID);
  if (view.tab !== 'live' || !shown(win)) return false;
  view.n += 1;
  win?.querySelectorAll('[data-cams-cam]').forEach((tile) => {
    if (tile.classList.contains('is-streaming')) return;
    const img = /** @type {HTMLImageElement | null} */ (tile.querySelector('img'));
    const cam = /** @type {HTMLElement} */ (tile).dataset.camsCam || '';
    if (img) img.src = liveUrl(cam, view.n);
  });
  return true;
}

/** Closes all active WebRTC peer connections cleanly. */
export function stopLiveStreams() {
  for (const pc of _peers.values()) {
    try {
      pc.close();
    } catch {
      // peer already closed
    }
  }
  _peers.clear();
}

function _triggerLiveFallback() {
  if (view.streamMode !== 'live') return;
  stopLiveStreams();
  view.streamMode = 'snapshot';
  view.liveFallback = true;
  const box = body();
  if (box && view.tab === 'live' && view.cameras.length) {
    box.innerHTML = liveHtml(view.cameras, view.n);
  }
}

/** Connects one camera tile to the RBAC-proxied WebRTC stream, falling back to snapshots if unavailable. */
export async function connectLiveStream(tile, camera) {
  if (typeof window.RTCPeerConnection !== 'function') {
    _triggerLiveFallback();
    return false;
  }
  const prevPeer = _peers.get(camera);
  if (prevPeer) {
    try {
      prevPeer.close();
    } catch {
      // previous peer already closed
    }
    _peers.delete(camera);
  }
  const pc = new window.RTCPeerConnection();
  _peers.set(camera, pc);
  try {
    pc.addTransceiver('video', { direction: 'recvonly' });
    pc.ontrack = (ev) => {
      if (_peers.get(camera) !== pc || !tile.isConnected) return;
      const pic = tile.querySelector('.cams-pic');
      if (!pic) return;
      let vid = /** @type {HTMLVideoElement | null} */ (pic.querySelector('video.cams-live-video'));
      if (!vid) {
        vid = document.createElement('video');
        vid.className = 'cams-live-video';
        vid.autoplay = true;
        vid.muted = true;
        vid.playsInline = true;
        pic.appendChild(vid);
      }
      const stream = ev.streams?.[0] || new MediaStream([ev.track]);
      vid.srcObject = stream;
      tile.classList.add('is-streaming');
    };
    pc.onconnectionstatechange = () => {
      if (pc.connectionState === 'failed' || pc.connectionState === 'disconnected') {
        if (_peers.get(camera) === pc) _triggerLiveFallback();
      }
    };
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    const res = await api.post(`/api/cameras/live/${encodeURIComponent(camera)}/webrtc`, {
      sdp: pc.localDescription?.sdp || offer.sdp || '',
    });
    if (_peers.get(camera) !== pc) return false;
    if (!res?.sdp) throw new Error('no-sdp');
    await pc.setRemoteDescription({ type: 'answer', sdp: res.sdp });
    return true;
  } catch {
    try {
      pc.close();
    } catch {
      // ignore close errors
    }
    if (_peers.get(camera) === pc) _peers.delete(camera);
    _triggerLiveFallback();
    return false;
  }
}

function startLiveStreams(box) {
  stopLiveStreams();
  if (view.streamMode !== 'live' || !box) return;
  const tiles = [...box.querySelectorAll('.cams-tile[data-cams-cam]')];
  if (!tiles.length) return;
  if (typeof window.RTCPeerConnection !== 'function') {
    _triggerLiveFallback();
    return;
  }
  for (const tile of tiles) {
    const cam = /** @type {HTMLElement} */ (tile).dataset.camsCam || '';
    if (cam) void connectLiveStream(tile, cam);
  }
}

function applyTimelinePositions(box) {
  if (!box) return;
  box.querySelectorAll('[data-cams-tl-event]').forEach((el) => {
    const h = /** @type {HTMLElement} */ (el);
    const left = Number(h.dataset.tlLeft || 0);
    const width = Number(h.dataset.tlWidth || 0.8);
    h.style.left = `${left}%`;
    h.style.width = `${width}%`;
  });
}

function stopLive() {
  stopLiveStreams();
  if (view.timer) clearInterval(view.timer);
  view.timer = 0;
}

function startLive() {
  if (view.timer) clearInterval(view.timer);
  view.timer = /** @type {any} */ (setInterval(liveRound, LIVE_EVERY_MS));
}

function markTabs() {
  document.querySelectorAll(`#${WIN_ID} [data-cams-tab]`).forEach((b) => {
    b.setAttribute('aria-pressed', String(/** @type {HTMLElement} */ (b).dataset.camsTab === view.tab));
  });
}

/** Draws the chosen tab. */
function exitCameraFullscreen(win = document.getElementById(WIN_ID)) {
  if (!win) return false;
  const openTiles = [...win.querySelectorAll('.cams-tile.kb-phone-fullscreen, .cams-tile.is-big')];
  const hadFs = openTiles.some((tEl) => tEl.classList.contains('kb-phone-fullscreen'));
  if (!hadFs && !document.body.classList.contains('phone-shell')) return false;
  if (!openTiles.length) {
    if (!document.querySelector('.kb-phone-fullscreen')) {
      document.body.classList.remove('kb-phone-fs-open');
    }
    _fsReturnFocus = null;
    return false;
  }
  openTiles.forEach((tEl) => {
    tEl.classList.remove('kb-phone-fullscreen', 'is-big');
  });
  if (!document.querySelector('.kb-phone-fullscreen')) {
    document.body.classList.remove('kb-phone-fs-open');
  }
  const ret = _fsReturnFocus;
  _fsReturnFocus = null;
  if (ret && ret.isConnected) ret.focus();
  return true;
}

function closeEventModal(win = document.getElementById(WIN_ID)) {
  if (!win) return false;
  const back = win.querySelector('[data-cams-ev-back]');
  if (!back) return false;
  const video = /** @type {HTMLVideoElement | null} */ (back.querySelector('video'));
  if (video) {
    try {
      video.pause();
      video.removeAttribute('src');
      video.load();
    } catch {
      // jsdom or detached media element
    }
  }
  back.remove();
  const ret = _evReturnFocus;
  _evReturnFocus = null;
  if (ret && ret.isConnected) ret.focus();
  return true;
}

function openEventModal(eventId, trigger) {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  const ev = view.events.find((x) => x && x.id === eventId);
  if (!ev) return;
  closeEventModal(win);
  _evReturnFocus = trigger || /** @type {HTMLElement | null} */ (document.activeElement);
  win.insertAdjacentHTML('beforeend', eventModalHtml(ev));
  const video = /** @type {HTMLVideoElement | null} */ (win.querySelector('.cams-ev-video'));
  const noClip = /** @type {HTMLElement | null} */ (win.querySelector('[data-cams-ev-noclip]'));
  video?.addEventListener('error', () => {
    video.hidden = true;
    if (noClip) noClip.hidden = false;
  });
  /** @type {HTMLElement | null} */ (win.querySelector('[data-cams-ev-close]'))?.focus();
}

export async function show(tab = view.tab) {
  exitCameraFullscreen();
  closeEventModal();
  const seq = ++view.seq;
  view.tab = tab;
  markTabs();
  const box = body();
  if (!box) return;
  try {
    if (tab !== 'live') stopLiveStreams();
    if (tab === 'events') {
      const qs = new URLSearchParams();
      if (view.label) qs.set('label', view.label);
      if (view.camera) qs.set('camera', view.camera);
      if (view.day) qs.set('day', view.day);
      const q = qs.toString() ? `?${qs.toString()}` : '';
      const res = await api.get(`/api/cameras/events${q}`);
      if (seq !== view.seq) return;
      view.events = res?.events || [];
      box.innerHTML = eventsHtml(view.events, view.label, view.cameras, view.camera, view.day);
      applyTimelinePositions(box);
      const chipsEl = /** @type {HTMLElement | null} */ (box.querySelector('.cams-chips'));
      if (chipsEl) attachFilterChipBar(chipsEl);
    } else if (tab === 'settings') {
      const res = await api.get('/api/cameras/viewers');
      if (seq !== view.seq) return;
      box.innerHTML = settingsHtml(res?.cameras || [], res?.people || []);
    } else {
      view.snoozeMenuCam = '';
      box.innerHTML = view.cameras.length ? liveHtml(view.cameras, view.n) : '';
      if (view.cameras.length) {
        if (view.streamMode === 'live') startLiveStreams(box);
        void loadSnoozes(seq);
      }
    }
  } catch (err) {
    if (seq !== view.seq) return;
    box.innerHTML = html`<p class="cams-empty" role="alert">${failed(err)}</p>`;
  }
}

async function loadSnoozes(seq) {
  try {
    const res = await api.get('/api/cameras/snooze');
    if (seq !== view.seq || view.tab !== 'live' || !res || typeof res.snooze !== 'object') return;
    const prev = JSON.stringify(view.snooze);
    view.snooze = res.snooze || {};
    if (JSON.stringify(view.snooze) !== prev) {
      const box = body();
      if (box && view.cameras.length) {
        box.innerHTML = liveHtml(view.cameras, view.n);
        if (view.streamMode === 'live') startLiveStreams(box);
      }
    }
  } catch {
    // snooze endpoint optional when offline or in legacy mocks
  }
}

async function applySnooze(camera, duration) {
  view.snoozeMenuCam = '';
  try {
    const res = await api.put('/api/cameras/snooze', { camera, duration });
    view.snooze = res?.snooze || {};
  } catch {
    // keep current state on network failure
  }
  const box = body();
  if (box && view.tab === 'live' && view.cameras.length) {
    box.innerHTML = liveHtml(view.cameras, view.n);
    if (view.streamMode === 'live') startLiveStreams(box);
  }
}

async function save(btn) {
  const said = document.querySelector(`#${WIN_ID} [data-cams-said]`);
  const root = document.getElementById(WIN_ID);
  btn.disabled = true;
  try {
    await api.put('/api/cameras/viewers', { picks: root ? picksFrom(root) : {} });
    if (said) said.textContent = t('cams.saved', 'Saved.');
  } catch (err) {
    if (said) said.textContent = failed(err);
  } finally {
    btn.disabled = false;
  }
}

function onClick(e) {
  const el = /** @type {Element} */ (e.target);
  const tab = /** @type {HTMLElement | null} */ (el.closest('[data-cams-tab]'));
  if (tab) return show(tab.dataset.camsTab || 'live');
  const layoutBtn = /** @type {HTMLElement | null} */ (el.closest('[data-cams-layout]'));
  if (layoutBtn) {
    view.layout = saveLayout(layoutBtn.dataset.camsLayout || 'auto');
    const box = body();
    if (box && view.tab === 'live' && view.cameras.length) {
      box.innerHTML = liveHtml(view.cameras, view.n);
      if (view.streamMode === 'live') startLiveStreams(box);
    }
    return undefined;
  }
  const streamBtn = /** @type {HTMLElement | null} */ (el.closest('[data-cams-stream]'));
  if (streamBtn) {
    const nextMode = streamBtn.dataset.camsStream === 'live' ? 'live' : 'snapshot';
    view.streamMode = nextMode;
    view.liveFallback = false;
    const box = body();
    if (box && view.tab === 'live' && view.cameras.length) {
      if (nextMode !== 'live') stopLiveStreams();
      box.innerHTML = liveHtml(view.cameras, view.n);
      if (nextMode === 'live') startLiveStreams(box);
    }
    return undefined;
  }
  const snoozeOpenBtn = /** @type {HTMLElement | null} */ (el.closest('[data-cams-snooze-open]'));
  if (snoozeOpenBtn) {
    const cam = snoozeOpenBtn.dataset.camsSnoozeOpen || '';
    view.snoozeMenuCam = view.snoozeMenuCam === cam ? '' : cam;
    const box = body();
    if (box && view.tab === 'live' && view.cameras.length) {
      box.innerHTML = liveHtml(view.cameras, view.n);
      if (view.streamMode === 'live') startLiveStreams(box);
    }
    return undefined;
  }
  const snoozeOpt = /** @type {HTMLElement | null} */ (el.closest('[data-cams-snooze-dur]'));
  if (snoozeOpt) {
    const cam = snoozeOpt.dataset.camsSnoozeCam || '';
    const dur = snoozeOpt.dataset.camsSnoozeDur || 'off';
    if (cam) return applySnooze(cam, dur);
    return undefined;
  }
  const dayStep = /** @type {HTMLElement | null} */ (el.closest('[data-cams-day-step]'));
  if (dayStep) {
    const step = Number(dayStep.dataset.camsDayStep || 0);
    const base = view.day || (view.events[0]?.start ? utcDayString(view.events[0].start) : utcDayString());
    view.day = shiftUtcDay(base, step);
    return show('events');
  }
  if (el.closest('[data-cams-day-clear]')) {
    view.day = '';
    return show('events');
  }
  const tlBand = /** @type {HTMLElement | null} */ (el.closest('[data-cams-tl-event]'));
  if (tlBand) {
    openEventModal(tlBand.dataset.camsTlEvent || '', tlBand);
    return undefined;
  }
  const chip = /** @type {HTMLElement | null} */ (el.closest('[data-cams-label]'));
  if (chip) {
    view.label = chip.dataset.camsLabel || '';
    return show('events');
  }
  if (el.closest('[data-cams-ev-close]') || el.matches('[data-cams-ev-back]')) {
    closeEventModal();
    return undefined;
  }
  const evBtn = /** @type {HTMLElement | null} */ (el.closest('[data-cams-event]'));
  if (evBtn) {
    openEventModal(evBtn.dataset.camsEvent || '', evBtn);
    return undefined;
  }
  if (el.closest('[data-cams-fs-close]')) {
    exitCameraFullscreen();
    return undefined;
  }
  const big = el.closest('[data-cams-big]');
  if (big) {
    const tile = /** @type {HTMLElement | null} */ (big.closest('.cams-tile'));
    if (!tile) return undefined;
    if (document.body.classList.contains('phone-shell')) {
      if (tile.classList.contains('kb-phone-fullscreen')) {
        exitCameraFullscreen();
      } else {
        exitCameraFullscreen();
        _fsReturnFocus = /** @type {HTMLElement} */ (big);
        tile.classList.add('is-big', 'kb-phone-fullscreen');
        document.body.classList.add('kb-phone-fs-open');
        /** @type {HTMLElement | null} */ (tile.querySelector('[data-cams-fs-close]'))?.focus();
      }
      return undefined;
    }
    return tile.classList.toggle('is-big');
  }
  const btn = /** @type {HTMLButtonElement | null} */ (el.closest('[data-cams-save]'));
  if (btn) return save(btn);
  if (el.closest('[data-cams-alerts]'))
    return /** @type {any} */ (window).openManagementSection?.('mgmt-pane-notifications');
  const ctl = /** @type {HTMLElement | null} */ (el.closest('[data-camsw]'));
  if (ctl) return hide(ctl.dataset.camsw || 'min');
  return undefined;
}

function hide(how) {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  closeEventModal(win);
  exitCameraFullscreen(win);
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  stopLiveStreams();
  if (how === 'close') stopLive();
  const dm = /** @type {any} */ (window).DockManager;
  if (dm) (how === 'close' ? dm.closeWindow : dm.minimize).call(dm, DOCK_ID);
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  const ctl = (act, cls, key, words) =>
    html`<button
      class="win-btn ${cls}"
      data-camsw="${act}"
      title="${t(key, words)}"
      data-i18n-title="${key}"
      aria-label="${t(key, words)}"
      data-i18n-aria-label="${key}"
    ></button>`;
  const tab = (id, key, words) =>
    html`<button type="button" class="btn-pill-toggle" data-cams-tab="${id}" aria-pressed="false">${t(key, words)}</button>`;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${WIN_ID}" class="os-window cameras-window" role="dialog" aria-labelledby="cameras-title">
      <div class="os-window-header">
        <div class="os-window-title">
          <svg class="ic cams-ic" aria-hidden="true"><use href="${CAMS_ICON}" /></svg
          ><span id="cameras-title">${t('cams.title', 'Cameras')}</span>
        </div>
        <div class="os-window-controls">
          ${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}
        </div>
      </div>
      <nav class="cams-tabs" aria-label="${t('cams.title', 'Cameras')}" data-i18n-aria-label="cams.title">
        ${tab('live', 'cams.live', 'Live view')}${tab('events', 'cams.events', 'Seen lately')}
        <span class="cams-admin" hidden>${tab('settings', 'cams.settings', 'Settings')}</span>
      </nav>
      <p class="cams-empty" data-cams-state hidden></p>
      <div class="cams-body" data-cams-body></div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  win.addEventListener('click', onClick);
  win.addEventListener('change', (e) => {
    const target = /** @type {Element} */ (e.target);
    const sel = /** @type {HTMLSelectElement | null} */ (target.closest('[data-cams-cam-filter]'));
    if (sel) {
      view.camera = sel.value || '';
      void show('events');
      return;
    }
    const dayInput = /** @type {HTMLInputElement | null} */ (target.closest('[data-cams-day-input]'));
    if (dayInput) {
      view.day = dayInput.value || '';
      void show('events');
    }
  });
  const updateTimelineTip = (e) => {
    const band = /** @type {HTMLElement | null} */ (
      e.target instanceof Element ? e.target.closest('[data-cams-tl-event]') : null
    );
    if (!band) return;
    const tipEl = win.querySelector('[data-cams-tl-tip]');
    if (tipEl && band.dataset.tlTip) tipEl.textContent = band.dataset.tlTip;
  };
  win.addEventListener('mouseover', updateTimelineTip);
  win.addEventListener('focusin', updateTimelineTip);
  const closeSnoozeMenu = () => {
    if (!view.snoozeMenuCam) return false;
    view.snoozeMenuCam = '';
    const box = body();
    if (box && view.tab === 'live' && view.cameras.length) {
      box.innerHTML = liveHtml(view.cameras, view.n);
      if (view.streamMode === 'live') startLiveStreams(box);
    }
    return true;
  };
  win.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if (closeSnoozeMenu() || closeEventModal(win) || exitCameraFullscreen(win)) {
      e.preventDefault();
      e.stopPropagation();
    }
  });
  /** @type {any} */ (win).pageBack = () => closeSnoozeMenu() || closeEventModal(win) || exitCameraFullscreen(win);
  const tabsEl = /** @type {HTMLElement | null} */ (win.querySelector('.cams-tabs'));
  if (tabsEl) attachFilterChipBar(tabsEl);
  makeDraggable(win, win.querySelector('.os-window-header'), DOCK_ID);
  win.addEventListener('mousedown', () => bringToFront(win));
  return win;
}

function applyCameraState(win, state, { skipShow = false } = {}) {
  view.admin = !!state?.admin;
  view.cameras = state?.cameras || [];
  if (!view.cameras.length) {
    stopLiveStreams();
    exitCameraFullscreen(win);
  }
  const line = /** @type {HTMLElement | null} */ (win?.querySelector('[data-cams-state]'));
  const say = stateLine(state);
  if (line) {
    line.textContent = say;
    line.hidden = !say;
  }
  const admin = /** @type {HTMLElement | null} */ (win?.querySelector('.cams-admin'));
  if (admin) admin.hidden = !view.admin;
  const targetTab = view.tab === 'settings' && !view.admin ? 'live' : view.tab;
  if (skipShow) return Promise.resolve();
  return show(targetTab);
}

/** Reads Frigate's state again: the line on top, the cameras, and the Settings tab for administrators. */
export async function refresh() {
  const win = document.getElementById(WIN_ID);
  const line = /** @type {HTMLElement | null} */ (win?.querySelector('[data-cams-state]'));
  const rseq = ++view.refreshSeq;
  const hadCached = _lastState !== null && Boolean(body()?.childElementCount || line?.textContent);
  let state;
  try {
    state = await api.get('/api/cameras');
  } catch (err) {
    if (rseq !== view.refreshSeq) return null;
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (hadCached && status !== 401 && status !== 403) {
      return _lastState;
    }
    if (line) {
      line.textContent = failed(err);
      line.hidden = false;
    }
    stopLiveStreams();
    exitCameraFullscreen(win);
    view.cameras = [];
    const box = body();
    if (box) box.replaceChildren();
    return null;
  }
  if (rseq !== view.refreshSeq) return state;
  const same = _lastState !== null && isSwrSame(_lastState, state);
  _lastState = state;
  writeSwr('cameras:state', state);
  await applyCameraState(win, state, { skipShow: same && view.tab === 'live' && Boolean(body()?.childElementCount) });
  return state;
}

/** Opens the window (Start, the dock, #/cameras). */
export async function openCamerasApp() {
  const win = ensureWindow();
  const dm = /** @type {any} */ (window).DockManager;
  if (dm) {
    if (!dm.windows?.[DOCK_ID]?.el) dm.register(DOCK_ID, win, CAMS_ICON, t('cams.title', 'Cameras'));
    dm.restore(DOCK_ID);
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  bringToFront(win);
  applyPendingAppState(DOCK_ID);
  const cached = readSwr('cameras:state')?.data;
  if (cached) {
    _lastState = cached;
    void applyCameraState(win, cached, { skipShow: view.tab === 'events' || view.tab === 'settings' });
    if (view.tab === 'live') startLive();
  }
  KibotoEventBus.emit('window:open', { id: WIN_ID });
  await refresh();
  if (win.classList.contains('open') && !win.classList.contains('window-minimized')) {
    startLive();
  }
  return win;
}
setStateHooks(DOCK_ID, {
  serializeState: () => {
    const win = document.getElementById(WIN_ID);
    const active = win?.querySelector?.('[data-cams-tab][aria-pressed="true"]');
    return { v: 1, tab: String(active?.getAttribute('data-cams-tab') || 'live') };
  },
  restoreState: () => {
    // Cameras restores live overview cleanly without auto-playing unrequested streams
  },
});

let _camsUserKey = '';
function _resetCamerasSession() {
  stopLive();
  view.snooze = {};
  view.snoozeMenuCam = '';
  view.cameras = [];
  view.events = [];
  view.streamMode = 'snapshot';
  view.liveFallback = false;
  _lastState = null;
  const win = document.getElementById(WIN_ID);
  if (win) {
    const box = body();
    if (box) box.replaceChildren();
    hide('close');
  }
}

if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stopLiveStreams();
  });
}

KibotoEventBus.on?.('auth:logout', _resetCamerasSession);
KibotoEventBus.on?.('auth:required', _resetCamerasSession);
KibotoEventBus.on?.('session:user', (user) => {
  const next = user?.id != null ? `id:${user.id}` : user?.username ? `name:${user.username}` : '';
  if (_camsUserKey && next !== _camsUserKey) _resetCamerasSession();
  _camsUserKey = next;
});
