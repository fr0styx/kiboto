// Play on TV (later-cast-slides, the PhotosCastDialog and PhotosCastBar boards): a slideshow of an
// album's, a list's or the selection's photos on a TV that casting found (Videos' Chromecast, AirPlay
// and DLNA casting, backend/services/cast_slides.py). A question first: which TV (a speaker or a TV
// that shows films only can't be picked), how long each photo stays and Shuffle; videos are skipped
// and the server sends only photos the person may open. Then a bar at the bottom of Photos follows the
// show (Photo 3 of 40 on Living Room TV) with Previous, Pause or Play, Next and Stop; it comes back when
// Photos opens again while a show of this person's still runs, on this device or another.
// Words of its own (phcast): it imports nothing of Photos, only the shell's helpers.
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';

await loadTexts('phcast');

export const INTERVALS = [5, 10, 20, 30, 60];
export const POLL_MS = 3000;
export const MAX_PHOTOS = 1000;
const VIDEO = /\.(mp4|m4v|mov|mkv|avi|webm|mts|m2ts|3gp|wmv|mpg|mpeg)$/i;

/** @typedef {{id: string, name: string, kind: string, model?: string, photos?: boolean}} Device */
/** @typedef {{id: string, device: Device, state: string, paused: boolean, position: number, total: number,
 *   interval: number, shuffle: boolean, title: string, name: string, mine: boolean}} Show */

/** The bar's show and its poll; one at a time per page (a new show replaces the one followed). */
const S = {
  /** @type {Show|null} */ show: null,
  /** @type {HTMLElement|null} */ host: null,
  timer: 0,
};

const chevron = raw(
  '<svg class="pa-set-chev" viewBox="0 0 24 24" width="14" height="14" stroke="currentColor" stroke-width="2.5" fill="none" aria-hidden="true" focusable="false"><path d="M6 9l6 6 6-6"/></svg>'
);
const icon = (/** @type {string} */ name) =>
  html`<svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${name}" /></svg>`;

/** The photos of a list that go: no videos, each once, at most MAX_PHOTOS. */
export function photosOnly(/** @type {string[]} */ paths) {
  return [...new Set(paths.filter((p) => p && !VIDEO.test(p)))].slice(0, MAX_PHOTOS);
}

/** "Every 10 seconds". */
export const everyText = (/** @type {number} */ s) =>
  s >= 60
    ? t('phcast.every_min', 'Every minute')
    : t('phcast.every_s', '{n, plural, one {Every second} other {Every # seconds}}', { n: s });

/** What the bar says: the photo shown of how many, on which TV, and whether it waits. */
export function stateText(/** @type {Show} */ s) {
  const tv = s.device?.name || t('phcast.a_tv', 'the TV');
  if (s.state === 'starting' || !s.position) return t('phcast.starting', 'Sending to {tv}…', { tv });
  if (s.state === 'lost') return t('phcast.lost', '{tv} stopped answering. The slideshow ended.', { tv });
  if (s.state === 'ended') return t('phcast.ended', 'The slideshow on {tv} ended.', { tv });
  const where = t('phcast.photo_of', 'Photo {n} of {total} on {tv}', { n: s.position, total: s.total, tv });
  return s.paused ? `${where} · ${t('phcast.paused', 'Paused')}` : where;
}

/** The question's markup: the TVs (those that can't show photos greyed, with why), how long each
 *  photo stays, Shuffle. `n` photos go; `looking` while the network is asked again. */
export function dialogHtml(/** @type {Device[]} */ devices, /** @type {number} */ n, looking = false) {
  const usable = devices.filter((d) => d.photos);
  const first = usable[0]?.id || '';
  const opt = (/** @type {Device} */ d) =>
    html`<label class="pa-rawask-opt${d.photos ? '' : ' is-off'}"><input type="radio" name="pa-tv" value="${d.id}"${d.id === first ? raw(' checked') : ''}${d.photos ? '' : raw(' disabled')} />
      <span class="pa-tv-dev"><span class="pa-tv-name">${d.name}</span><span class="pa-tv-kind">${
        d.photos ? d.model || kindName(d.kind) : t('phcast.films_only', 'Shows films only')
      }</span></span></label>`;
  const list = devices.length
    ? html`<fieldset class="pa-rawask-opts"><legend class="sr-only">${t('phcast.which', 'Which TV?')}</legend>${devices.map(opt)}</fieldset>`
    : html`<p class="pa-rawask-text" role="status">${
        looking ? t('phcast.looking', 'Looking for TVs…') : t('phcast.none', 'No TV found on the home network.')
      }</p>`;
  return html`<form class="pa-rawask pa-tv-ask" role="dialog" aria-modal="true" aria-labelledby="pa-tv-title">
    <h2 class="pa-rawask-title" id="pa-tv-title">${t('phcast.title', 'Play on TV')}</h2>
    <p class="pa-rawask-text">${t('phcast.count', '{n, plural, one {# photo} other {# photos}}. Videos are skipped.', { n })}</p>
    ${list}
    <button type="button" class="pa-set-link" data-tv-look${looking ? raw(' disabled') : ''}>${t('phcast.look', 'Look again')}</button>
    <label class="pa-set-row is-pick"><span class="pa-set-what"><span class="pa-set-label">${t('phcast.each', 'Each photo stays')}</span></span>
      <span class="pa-set-pick"><select class="pa-set-select" data-tv-interval>${INTERVALS.map(
        (s) => html`<option value="${s}"${s === 10 ? raw(' selected') : ''}>${everyText(s)}</option>`
      )}</select>${chevron}</span></label>
    <label class="pa-set-row is-switch"><span class="pa-set-what"><span class="pa-set-label">${t('phcast.shuffle', 'Shuffle')}</span></span>
      <input type="checkbox" role="switch" class="pa-onoff" data-tv-shuffle /></label>
    <div class="pa-rawask-btns">
      <button type="button" class="btn-pill-toggle is-ghost" data-tv-cancel>${t('common.cancel', 'Cancel')}</button>
      <button type="submit" class="btn-pill-toggle is-primary"${usable.length ? '' : raw(' disabled')}>${t('phcast.play', 'Play')}</button>
    </div>
  </form>`;
}

const kindName = (/** @type {string} */ kind) =>
  kind === 'chromecast' ? 'Chromecast' : kind === 'airplay' ? 'AirPlay' : kind === 'dlna' ? 'DLNA' : kind;

/** The bar's markup: what is on the TV and its buttons. */
export function barHtml(/** @type {Show} */ s) {
  const act = (/** @type {string} */ id, /** @type {string} */ ic, /** @type {string} */ words) =>
    html`<button type="button" class="pa-sel-act" data-tv-act="${id}" title="${words}">${icon(ic)}<span>${words}</span></button>`;
  const paused = s.paused;
  return html`<span class="pa-sel-count pa-tv-state" role="status" aria-live="polite">${icon('tv')}<span data-tv-text>${stateText(s)}</span></span>
    <div class="pa-sel-acts">
      ${act('previous', 'skip-back', t('phcast.previous', 'Previous'))}
      ${paused ? act('play', 'play', t('phcast.play', 'Play')) : act('pause', 'pause', t('phcast.pause', 'Pause'))}
      ${act('next', 'skip-forward', t('phcast.next', 'Next'))}
      ${act('stop', 'square', t('phcast.stop', 'Stop'))}
    </div>`;
}

/** Why a show could not start or be changed, in the person's language. */
const why = (/** @type {any} */ e) => e?.message || t('phcast.failed', 'The TV did not take that.');

/**
 * Asks which TV and starts the slideshow of `paths`; then the bar follows it.
 * @param {string[]} paths the photos (videos are left out here and on the server)
 * @param {{title?: string, host?: HTMLElement|null}} [opts] `title`: the album's or list's name
 *   (what the TV shows under each photo when it shows a title); `host`: the Photos window
 */
export async function playOnTv(paths, opts = {}) {
  const list = photosOnly(paths);
  const host = opts.host || document.body;
  if (!list.length) {
    showToast(t('phcast.no_photos', 'No photos to show here.'), 'warn');
    return null;
  }
  const back = /** @type {HTMLElement|null} */ (document.activeElement);
  const wrap = document.createElement('div');
  wrap.className = 'pa-rawask-back';
  host.appendChild(wrap);
  /** @type {Device[]} */ let devices = [];
  const draw = (looking = false) => {
    wrap.innerHTML = String(dialogHtml(devices, list.length, looking));
    const form = /** @type {HTMLFormElement} */ (wrap.querySelector('form'));
    form.querySelector('[data-tv-look]')?.addEventListener('click', () => look(true));
    form.querySelector('[data-tv-cancel]')?.addEventListener('click', () => done(null));
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      start(form);
    });
    /** @type {HTMLElement|null} */ (form.querySelector('input:checked, [data-tv-look]'))?.focus();
  };
  const look = async (refresh = false) => {
    draw(true);
    try {
      devices = (await api.get(`/api/cast/devices?${refresh ? 'refresh=true' : 'look=true'}`, { dedupe: false }))
        .devices;
    } catch (e) {
      showToast(why(e), 'error');
    }
    if (wrap.isConnected) draw(false);
  };
  /** @type {(v: Show|null) => void} */ let resolve = () => {};
  const finished = new Promise((r) => (resolve = r));
  const done = (/** @type {Show|null} */ show) => {
    wrap.remove();
    if (back?.isConnected) back.focus();
    resolve(show);
  };
  const start = async (/** @type {HTMLFormElement} */ form) => {
    const device = /** @type {HTMLInputElement|null} */ (form.querySelector('input[name="pa-tv"]:checked'))?.value;
    if (!device) return;
    const submit = /** @type {HTMLButtonElement} */ (form.querySelector('[type="submit"]'));
    submit.disabled = true;
    try {
      const show = await api.post('/api/cast/slideshows', {
        device,
        paths: list,
        interval: Number(/** @type {HTMLSelectElement} */ (form.querySelector('[data-tv-interval]')).value),
        shuffle: /** @type {HTMLInputElement} */ (form.querySelector('[data-tv-shuffle]')).checked,
        title: String(opts.title || '').slice(0, 200),
      });
      done(show);
      follow(show, host);
    } catch (e) {
      submit.disabled = false;
      showToast(why(e), 'error');
    }
  };
  wrap.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    e.stopPropagation(); // the question closes, not Photos behind it
    done(null);
  });
  wrap.addEventListener('click', (e) => {
    if (e.target === wrap) done(null);
  });
  look(false);
  return finished;
}

/** The bar in the Photos window (above the selection bar), made when first needed. */
function barEl(/** @type {HTMLElement} */ host) {
  const main = /** @type {HTMLElement|null} */ (host.querySelector('.pa-main')) || host;
  let bar = /** @type {HTMLElement|null} */ (main.querySelector('[data-pa-castbar]'));
  if (!bar) {
    bar = document.createElement('div');
    bar.className = 'pa-selbar pa-castbar';
    bar.dataset.paCastbar = '';
    bar.setAttribute('role', 'region');
    bar.setAttribute('aria-label', t('phcast.bar', 'Slideshow on TV'));
    main.insertBefore(bar, main.querySelector('[data-pa-selbar]'));
    bar.addEventListener('click', (e) => {
      const b = /** @type {HTMLElement|null} */ (/** @type {Element} */ (e.target).closest('[data-tv-act]'));
      if (b) control(b.dataset.tvAct || '');
    });
  }
  return bar;
}

/** Draws the bar for the show followed (or takes it away). Only the words change while the same
 *  buttons stay, so focus stays on the button pressed. */
export function drawBar(/** @type {HTMLElement|null} */ host = S.host) {
  if (!host) return;
  const bar = barEl(host);
  const s = S.show;
  bar.hidden = !s;
  if (!s) {
    bar.innerHTML = '';
    return;
  }
  const text = bar.querySelector('[data-tv-text]');
  const pausedNow = Boolean(bar.querySelector('[data-tv-act="play"]'));
  if (text && pausedNow === s.paused) text.textContent = stateText(s);
  else {
    const had = /** @type {HTMLElement|null} */ (bar.querySelector('[data-tv-act]:focus'))?.dataset.tvAct;
    bar.innerHTML = String(barHtml(s));
    const again = had === 'pause' ? 'play' : had === 'play' ? 'pause' : had;
    if (again) /** @type {HTMLElement|null} */ (bar.querySelector(`[data-tv-act="${again}"]`))?.focus();
  }
}

function stopPolling() {
  clearInterval(S.timer);
  S.timer = 0;
}

/** Follows a show: the bar, and a look every POLL_MS until it ends. */
export function follow(/** @type {Show} */ show, /** @type {HTMLElement} */ host) {
  S.show = show;
  S.host = host;
  drawBar(host);
  stopPolling();
  S.timer = /** @type {any} */ (setInterval(poll, POLL_MS));
}

/** The show ended (or was stopped): the bar goes, with a word on why when the TV ended it. */
function end(/** @type {Show|null} */ last) {
  stopPolling();
  if (last && (last.state === 'lost' || last.state === 'ended')) showToast(stateText(last), 'info');
  S.show = null;
  drawBar();
}

export async function poll() {
  const s = S.show;
  if (!s) return;
  if (!S.host?.isConnected || !S.host.classList.contains('open')) return stopPolling(); // Photos closed: the show goes on, the bar comes back on open
  try {
    const now = await api.get(`/api/cast/slideshows/${encodeURIComponent(s.id)}`, { dedupe: false });
    if (S.show?.id !== s.id) return undefined;
    if (now.state === 'ended' || now.state === 'lost') return end(now);
    S.show = now;
    drawBar();
  } catch (e) {
    const st = /** @type {any} */ (e)?.status;
    if (st === 404 || st === 401 || st === 403) end(null);
  }
  return undefined;
}

/** One of the bar's buttons. */
export async function control(/** @type {string} */ action) {
  const s = S.show;
  if (!s) return;
  try {
    if (action === 'stop') {
      await api.delete(`/api/cast/slideshows/${encodeURIComponent(s.id)}`);
      end(null);
      showToast(t('phcast.stopped', 'Slideshow stopped'), 'success');
      return;
    }
    S.show = await api.post(`/api/cast/slideshows/${encodeURIComponent(s.id)}/control`, { action });
    drawBar();
  } catch (e) {
    if (/** @type {any} */ (e)?.status === 404) end(null);
    else showToast(why(e), 'error');
  }
}

/** Photos opened while casting is on: a show of this person's that still runs gets its bar back. */
export async function resume(/** @type {HTMLElement} */ host) {
  if (S.show && S.host === host && S.timer) return S.show;
  try {
    const shows = (await api.get('/api/cast/slideshows', { dedupe: false }))?.slideshows || [];
    const mine = shows.find((/** @type {Show} */ s) => s.mine && s.state !== 'ended' && s.state !== 'lost');
    if (mine) follow(mine, host);
    return mine || null;
  } catch {
    return null; // casting turned off meanwhile: no bar
  }
}

/** Leaves the bar (tests; Photos' window closed or signed out). */
export function forget() {
  stopPolling();
  const host = S.host;
  S.show = null;
  S.host = null;
  if (host?.isConnected) {
    const bar = /** @type {HTMLElement | null} */ (host.querySelector('[data-pa-castbar]'));
    if (bar) {
      bar.hidden = true;
      bar.innerHTML = '';
    }
  }
}

KibotoEventBus.on?.('auth:logout', forget);
KibotoEventBus.on?.('photos:close', forget);
