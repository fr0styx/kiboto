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
import { formatDateTime } from '../format.js';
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

const view = {
  tab: 'live',
  label: '',
  admin: false,
  cameras: /** @type {string[]} */ ([]),
  timer: 0,
  n: 0,
  seq: 0,
  refreshSeq: 0,
};
/** @type {any} */
let _lastState = null;
/** @type {HTMLElement | null} */
let _fsReturnFocus = null;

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

/** The live grid: one picture per camera; a click makes it big. */
export function liveHtml(cameras, n) {
  return `<ul class="cams-grid" role="list">${cameras
    .map((c) => {
      const name = escapeHtml(cameraName(c));
      const closeLabel = escapeHtml(t('preview.restore', 'Exit fullscreen'));
      return `<li class="cams-tile" data-cams-cam="${escapeHtml(c)}">
        <div class="cams-fs-bar">
          <span class="cams-fs-title">${name}</span>
          <button type="button" class="cams-fs-close" data-cams-fs-close aria-label="${closeLabel}" title="${closeLabel}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-x" /></svg></button>
        </div>
        <button type="button" class="cams-pic" data-cams-big aria-label="${escapeHtml(t('cams.bigger', 'Show {name} bigger', { name: cameraName(c) }))}">
          <img alt="${name}" src="${escapeHtml(liveUrl(c, n))}" decoding="async" />
        </button>
        <span class="cams-name">${name}</span>
      </li>`;
    })
    .join('')}</ul>`;
}

/** When an event began, in the reader's own way of writing dates. */
export function whenText(secs) {
  return secs ? formatDateTime(Number(secs), undefined, '') : '';
}

/** Seen lately: the filter, then one row per event with its picture. */
export function eventsHtml(events, label) {
  const chip = (value, words) =>
    `<button type="button" class="btn-pill-toggle" data-cams-label="${value}" aria-pressed="${label === value}">${escapeHtml(words)}</button>`;
  const chips = `<div class="cams-chips" role="group" aria-label="${escapeHtml(t('cams.filter', 'Show'))}" data-i18n-aria-label="cams.filter">${chip('', t('cams.all_objects', 'Everything'))}${chip('person', t('cams.people', 'People'))}${chip('car', t('cams.cars', 'Cars'))}${chip('dog', t('cams.dogs', 'Dogs'))}${chip('cat', t('cams.cats', 'Cats'))}${chip('bicycle', t('cams.bicycles', 'Bicycles'))}${chip('motorcycle', t('cams.motorcycles', 'Motorcycles'))}${chip('bird', t('cams.birds', 'Birds'))}</div>`;
  if (!events.length)
    return `${chips}<p class="cams-empty">${escapeHtml(t('cams.no_events', 'Nothing seen lately.'))}</p>`;
  const rows = events
    .map((e) => {
      const what = t('cams.seen_on', '{what} on {camera}', { what: labelText(e.label), camera: cameraName(e.camera) });
      const pic = signedUrl(`/api/cameras/events/${encodeURIComponent(e.id)}/thumbnail`);
      return `<li class="cams-event">
        <img class="cams-thumb" alt="" src="${escapeHtml(pic)}" loading="lazy" decoding="async" />
        <span class="cams-ev-words"><span class="cams-ev-what">${escapeHtml(what)}</span>
        <span class="cams-ev-when">${escapeHtml(whenText(e.start))} · ${escapeHtml(t('cams.sure', '{n}% sure', { n: Math.round((e.score || 0) * 100) }))}</span></span>
      </li>`;
    })
    .join('');
  return `${chips}<ul class="cams-events" role="list">${rows}</ul>`;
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
    const img = /** @type {HTMLImageElement | null} */ (tile.querySelector('img'));
    const cam = /** @type {HTMLElement} */ (tile).dataset.camsCam || '';
    if (img) img.src = liveUrl(cam, view.n);
  });
  return true;
}

function stopLive() {
  if (view.timer) clearInterval(view.timer);
  view.timer = 0;
}

function startLive() {
  stopLive();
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

export async function show(tab = view.tab) {
  exitCameraFullscreen();
  const seq = ++view.seq;
  view.tab = tab;
  markTabs();
  const box = body();
  if (!box) return;
  try {
    if (tab === 'events') {
      const q = view.label ? `?label=${view.label}` : '';
      const res = await api.get(`/api/cameras/events${q}`);
      if (seq !== view.seq) return;
      box.innerHTML = eventsHtml(res?.events || [], view.label);
      const chipsEl = /** @type {HTMLElement | null} */ (box.querySelector('.cams-chips'));
      if (chipsEl) attachFilterChipBar(chipsEl);
    } else if (tab === 'settings') {
      const res = await api.get('/api/cameras/viewers');
      if (seq !== view.seq) return;
      box.innerHTML = settingsHtml(res?.cameras || [], res?.people || []);
    } else {
      box.innerHTML = view.cameras.length ? liveHtml(view.cameras, view.n) : '';
    }
  } catch (err) {
    if (seq !== view.seq) return;
    box.innerHTML = html`<p class="cams-empty" role="alert">${failed(err)}</p>`;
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
  const chip = /** @type {HTMLElement | null} */ (el.closest('[data-cams-label]'));
  if (chip) {
    view.label = chip.dataset.camsLabel || '';
    return show('events');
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
  exitCameraFullscreen(win);
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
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
  win.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if (exitCameraFullscreen(win)) {
      e.preventDefault();
      e.stopPropagation();
    }
  });
  /** @type {any} */ (win).pageBack = () => exitCameraFullscreen(win);
  const tabsEl = /** @type {HTMLElement | null} */ (win.querySelector('.cams-tabs'));
  if (tabsEl) attachFilterChipBar(tabsEl);
  makeDraggable(win, win.querySelector('.os-window-header'), DOCK_ID);
  win.addEventListener('mousedown', () => bringToFront(win));
  return win;
}

function applyCameraState(win, state, { skipShow = false } = {}) {
  view.admin = !!state?.admin;
  view.cameras = state?.cameras || [];
  if (!view.cameras.length) exitCameraFullscreen(win);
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
