/**
 * Front panel (frontcv-a; "Front screen" until frontcv-c): the app for the small screen, the light and
 * the copy button on the front of the NAS, built to the FrontScreen board. Its dock id stays 'console'
 * and its window id 'fsapp-window', so pins, saved windows and old links still find it. One window
 * with three tabs:
 *
 * - Screen: what the screen shows now (the live screen itself, moved into the window while it is open,
 *   with previous / pause / next), the pages with a sentence each, a Show switch and drag order, and
 *   beside them the screen's on/off, brightness and night (22:00 to 07:00 at 15 %, the clock page),
 *   the page speed, the style, the colours and "Warnings jump to the front". The screen's rarer
 *   settings (start-up animation, the overview's cards, a colour of your own) are under More: the
 *   Hardware page's own section, moved in.
 * - frontcv-b: "Turn off when idle" (off, or after 10 min / 30 min / 1 h; a warning, a card copy or a
 *   press of the front button brings the screen back) and Colours "Same as Appearance" (the first
 *   administrator's look, mapped to the screen's palettes by the server: front_screen.screen_prefs).
 * - Front light and Copy button (owner, 13 Dec): the Hardware page's own sections, moved in while the
 *   window is open, so one set of controls serves both and Settings › Hardware & power links here.
 *
 * - fpfix-a: where the screen is drawn without a browser (LCD_RENDERER=pil), "Showing now" and the page
 *   list show the device's own frame (GET /api/lcd/preview.png), not the web copy; with the browser
 *   renderer the web copy is the frame. The page list follows the server's order rules (pageOrder,
 *   shownPages: front_screen.py, one table for both in __tests__/fixtures/lcd_page_order.json). More
 *   holds what the cards above do not: the overview's cards, your own colour and crisp text, the
 *   clock, and the start-up animation last (front-screen-lazy.css orders and hides the moved cards).
 *
 * The server checks every change (POST /api/screen and /api/lcd/page need system:config); people who
 * may not change it see the same window with the controls off. Loaded the first time it opens.
 */
import { api, signedUrl } from '../api.js';
import { loadTexts, t } from '../i18n.js';
import { html } from '../html.js';
import { state } from '../state.js';
import { showToast } from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import { bringToFront, makeDraggable } from './dock.js';
import { dayWords } from './lcd-hold.js';
import '../styles/front-screen-lazy.css';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('front');

export const WIN_ID = 'fsapp-window';
export const DOCK_ID = 'console';
const ICON = '#i-screen';

/** The screen's pages by index (backend/services/front_screen.py PAGES). */
export const PAGES = ['overview', 'drives', 'network', 'copy', 'clock'];
/** The screen's size: the device's frame, "Showing now" and each page's picture. */
export const SCREEN_W = 640;
export const SCREEN_H = 172;
const FRAME_MS = 1000; // "Showing now" asks for a new frame at most once a second (the server keeps one that long)
const THUMB_MS = 10000; // the page list's pictures, every ten seconds or after a change
const PAGE_NAME = {
  overview: () => t('hwo.tab', 'Overview'),
  drives: () => t('dh.drives', 'Drives'),
  network: () => t('mgmt.network_sec_title', 'Network'),
  copy: () => t('fscr.p_copy', 'Storage and card copies'),
  clock: () => t('widget.clock', 'Clock'),
};
const PAGE_WHAT = {
  overview: () => t('fscr.w_overview', 'All good or not, the address, storage, drives and the time.'),
  drives: () => t('fscr.w_drives', 'Each bay: healthy, asleep or needs a look, and how warm.'),
  network: () => t('fscr.w_network', 'Speed in and out, and the highest since the start.'),
  copy: () => t('fscr.w_copy', 'The storage array, and a card copy while one runs.'),
  clock: () => t('fscr.w_clock', 'A big, dim clock. Shown at night by itself.'),
};
const THEMES = ['cyber', 'amber', 'emerald', 'sapphire', 'amethyst', 'crimson', 'light'];
const THEME_NAME = {
  cyber: () => t('settings.theme_chip_cyber', 'Cyber'),
  amber: () => t('settings.theme_chip_amber', 'Amber'),
  emerald: () => t('settings.theme_chip_emerald', 'Emerald'),
  sapphire: () => t('settings.theme_chip_sapphire', 'Sapphire'),
  amethyst: () => t('settings.theme_chip_amethyst', 'Amethyst'),
  crimson: () => t('settings.theme_chip_crimson', 'Crimson'),
  light: () => t('settings.theme_chip_light', 'White'),
};
/** @type {[number, string, string][]} */
const SPEEDS = [
  [0, 'settings.autocycle_off', 'Off (manual / button)'],
  [5, 'settings.autocycle_5', 'Every 5 seconds'],
  [10, 'settings.autocycle_10', 'Every 10 seconds'],
  [15, 'settings.autocycle_15', 'Every 15 seconds'],
  [30, 'settings.autocycle_30', 'Every 30 seconds'],
];
/** "Turn off when idle": seconds (backend/hardware/screen.py IDLE_CHOICES) and their words.
 * @type {[number, () => string][]} */
const IDLE = [
  [0, () => t('hdsleep.off', 'Off')],
  [600, () => t('hdsleep.after', 'After {time}', { time: t('hdsleep.n_min', '{n} minutes', { n: 10 }) })],
  [1800, () => t('hdsleep.after', 'After {time}', { time: t('hdsleep.n_min', '{n} minutes', { n: 30 }) })],
  [3600, () => t('hdsleep.after', 'After {time}', { time: t('hdsleep.one_hour', '1 hour') })],
];
/** The Colours choice that follows the first administrator's look (front_screen.APPEARANCE). */
export const SAME_LOOK = 'appearance';
/** Tab -> the Hardware page's sections it holds (management-window.html). */
export const TAB_PANES = {
  screen: ['mgmt-pane-hardware-lcd'],
  light: ['mgmt-pane-hardware-led'],
  copy: ['mgmt-pane-hardware-copy', 'mgmt-pane-copy'],
};
/** A Hardware page section, or an old address of it, -> the tab that holds it now. */
export function tabForPane(pane) {
  const p = String(pane || '');
  if (/hardware-led/.test(p)) return 'light';
  if (/hardware-copy|pane-copy|sec-copy|ingest/.test(p)) return 'copy';
  return 'screen';
}

/** The machine has a front screen Kiboto can drive: the app is listed and holds the panel's settings. */
export function hasFrontScreen(stats = state.latestStats) {
  const s = stats || {};
  return Boolean(s.peripherals?.fb_active || s.hardware?.has_lcd);
}

/** Which tabs this machine has: the light bar and the copy button only where they are. */
export function tabsFor(stats = state.latestStats) {
  const s = stats || {};
  const p = s.peripherals || {};
  const h = s.hardware || {};
  const slots = s.media_slots || {};
  const out = ['screen'];
  if (p.led_ready || h.has_mcu || p.led_port || h.is_zettlabs) out.push('light');
  if (slots.sd?.dev || slots.tf?.dev || h.has_copy_button) out.push('copy');
  return out;
}

/** Whether the signed-in person may change the screen (the routes need system:config). */
export function mayChange(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = user?.scopes || [];
  return ['*', 'system:*', 'system:config'].some((s) => scopes.includes(s));
}

let _win = /** @type {HTMLElement | null} */ (null);
let _cfg = /** @type {any} */ ({});
let _moved = /** @type {{ pane: HTMLElement, marker: Comment, display: string }[]} */ ([]);
let _screenHome = /** @type {Comment | null} */ (null);
let _off = /** @type {(() => void) | null} */ (null);
let _briTimer = /** @type {any} */ (null);
let _dragFrom = '';
let _brightnessOk = true;
let _prefs = /** @type {any} */ ({}); // the household's saved screen colours (GET /api/system/client-preferences)
let _renderer = ''; // what draws the device's screen (GET /api/lcd_status): 'pil', 'chromium' or ''
let _frameAt = 0;
let _framePage = -1;
let _thumbBump = 0;
const _thumbs = /** @type {Map<number, { img: HTMLImageElement, v: string }>} */ (new Map());

const svg = (/** @type {string} */ d) =>
  html`<svg class="fsapp-svg" viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"/></svg>`;
const PATHS = {
  prev: 'M15 6l-6 6 6 6',
  next: 'M9 6l6 6-6 6',
  pause: 'M9 5v14 M15 5v14',
  play: 'M8 5l11 7-11 7z',
  check: 'M5 12l5 5 9-10',
  grip: 'M9 6h.01 M15 6h.01 M9 12h.01 M15 12h.01 M9 18h.01 M15 18h.01',
};

function sw(/** @type {string} */ id, /** @type {string} */ labelledby, /** @type {boolean} */ on) {
  return html`<label class="switch fsapp-switch"><input type="checkbox" role="switch" id="${id}" aria-labelledby="${labelledby}" ${on ? 'checked' : ''}><span class="toggle-slider"></span></label>`;
}

function tabButton(/** @type {string} */ id, /** @type {string} */ words) {
  return html`<button type="button" role="tab" class="fsapp-tab" id="fsapp-tab-${id}" data-fsapp-tab="${id}" aria-controls="fsapp-pane-${id}" aria-selected="false">${words}</button>`;
}

function shell() {
  const ctl = (/** @type {string} */ a, /** @type {string} */ cls, /** @type {string} */ words) =>
    html`<button type="button" class="win-btn ${cls}" data-fsw="${a}" title="${words}" aria-label="${words}"></button>`;
  const speed = SPEEDS.map(([v, k, w]) => html`<option value="${v}">${t(k, w)}</option>`);
  const colours = [
    html`<option value="${SAME_LOOK}">${t('fscr.same_look', 'Same as Appearance')}</option>`,
    ...THEMES.map((id) => html`<option value="${id}">${THEME_NAME[id]()}</option>`),
  ];
  const idle = IDLE.map(([v, w]) => html`<option value="${v}">${w()}</option>`);
  return html`<div id="${WIN_ID}" class="os-window fsapp" role="dialog" aria-labelledby="fsapp-title" data-tab="screen">
    <div class="os-window-header">
      <div class="os-window-title"><svg class="ic fsapp-title-ic" aria-hidden="true"><use href="${ICON}"/></svg><span id="fsapp-title">${t('front.title', 'Front panel')}</span></div>
      <div class="os-window-controls">${ctl('min', 'min-btn', t('window.minimize', 'Minimize'))}${ctl('close', 'close-btn', t('window.close', 'Close'))}</div>
    </div>
    <div class="fsapp-top">
      <span class="fsapp-line">${t('fscr.line', 'The small screen on the front of this NAS: what it shows, and when')}</span>
      <span class="fsapp-live">${svg(PATHS.check)}${t('fscr.at_once', 'Changes show on the screen at once')}</span>
      <span class="fsapp-pill" data-fsapp-pill></span>
    </div>
    <nav class="fsapp-tabs" role="tablist" aria-label="${t('front.title', 'Front panel')}" data-i18n-aria-label="front.title">${tabButton('screen', t('cshare.screen', 'Screen'))}${tabButton('light', t('front.light', 'Front light'))}${tabButton('copy', t('hwo.tab_copy', 'Copy button'))}</nav>
    <div class="fsapp-body">
      <div class="fsapp-pane fsapp-screen" id="fsapp-pane-screen" role="tabpanel" aria-labelledby="fsapp-tab-screen">
        <div class="fsapp-main">
          <section class="fsapp-card fsapp-now" aria-labelledby="fsapp-now-title">
            <div class="fsapp-card-head">
              <h2 id="fsapp-now-title">${t('fscr.now', 'Showing now')}</h2>
              <span class="fsapp-note" data-fsapp-now></span>
              <div class="fsapp-steps">
                <button type="button" class="fsapp-icon-btn" data-fsapp="prev" title="${t('preview.prev', 'Previous')}" aria-label="${t('preview.prev', 'Previous')}" data-i18n-title="preview.prev" data-i18n-aria-label="preview.prev">${svg(PATHS.prev)}</button>
                <button type="button" class="fsapp-icon-btn" data-fsapp="hold" title="${t('video.pause', 'Pause')}" aria-label="${t('video.pause', 'Pause')}" data-i18n-title="video.pause" data-i18n-aria-label="video.pause" aria-pressed="false">${svg(PATHS.pause)}</button>
                <button type="button" class="fsapp-icon-btn" data-fsapp="next" title="${t('preview.next', 'Next')}" aria-label="${t('preview.next', 'Next')}" data-i18n-title="preview.next" data-i18n-aria-label="preview.next">${svg(PATHS.next)}</button>
              </div>
            </div>
            <div class="fsapp-frame" data-fsapp-frame><div class="fsapp-fit" data-fsapp-fit></div></div>
            <p class="fsapp-foot-note">${t('fscr.real_size', 'Real size 640 × 172, no touch. What you see here is what the screen shows, live.')}</p>
          </section>
          <section class="fsapp-pages-sec" aria-labelledby="fsapp-pages-title">
            <div class="fsapp-sec-head"><h2 id="fsapp-pages-title">${t('fscr.pages', 'Pages')}</h2><span class="fsapp-note">${t('fscr.pages_hint', 'Tick the pages to show. Drag to change the order.')}</span></div>
            <ol class="fsapp-pages" data-fsapp-pages></ol>
          </section>
          <details class="fsapp-more" data-fsapp-more><summary>${t('fm.m_more', 'More')}</summary><div class="fsapp-moved" data-fsapp-slot="screen"></div></details>
        </div>
        <aside class="fsapp-side">
          <section class="fsapp-card" aria-labelledby="fsapp-screen-title">
            <div class="fsapp-row"><h2 id="fsapp-screen-title">${t('cshare.screen', 'Screen')}</h2>${sw('fsapp-power', 'fsapp-screen-title', true)}</div>
            <div class="fsapp-row"><span class="fsapp-label" id="fsapp-bri-label">${t('settings.led_brightness', 'Brightness')}</span><span class="fsapp-val" data-fsapp-bri-val></span></div>
            <input type="range" class="custom-slider fsapp-range" id="fsapp-bri" min="1" max="100" step="1" aria-labelledby="fsapp-bri-label">
            <p class="fsapp-small" data-fsapp-bri-no hidden>${t('settings.backlight_unavailable', "This screen's brightness can't be changed from Kiboto here.")}</p>
            <div class="fsapp-tr"><div><span class="fsapp-label" id="fsapp-night-label">${t('fscr.night', 'Dim at night')}</span><span class="fsapp-small" data-fsapp-night-text></span></div>${sw('fsapp-night', 'fsapp-night-label', false)}</div>
            <div class="fsapp-row"><label class="fsapp-label" for="fsapp-idle">${t('fscr.idle', 'Turn off when idle')}</label><select id="fsapp-idle" class="tz-select-input fsapp-select">${idle}</select></div>
            <p class="fsapp-small">${t('fscr.idle_note', 'Comes back on by itself for a warning or a card copy, and with a press of the front button.')}</p>
          </section>
          <section class="fsapp-card" aria-labelledby="fsapp-look-title">
            <h2 id="fsapp-look-title">${t('fscr.look', 'Pages and look')}</h2>
            <div class="fsapp-row"><label class="fsapp-label" for="fsapp-speed">${t('fscr.speed', 'Next page every')}</label><select id="fsapp-speed" class="tz-select-input fsapp-select">${speed}</select></div>
            <div class="fsapp-row"><span class="fsapp-label" id="fsapp-style-label">${t('fscr.style', 'Style')}</span>
              <div class="fsapp-seg" role="radiogroup" aria-labelledby="fsapp-style-label">
                <button type="button" class="fsapp-seg-btn" role="radio" aria-checked="false" data-fsapp-style="classic">${t('apv.view_cards', 'Cards')}</button>
                <button type="button" class="fsapp-seg-btn" role="radio" aria-checked="false" data-fsapp-style="streamline">${t('fscr.big', 'Big and clear')}</button>
              </div></div>
            <p class="fsapp-small">${t('fscr.big_note', 'Big and clear: one reading at a time, high contrast.')}</p>
            <div class="fsapp-row"><label class="fsapp-label" for="fsapp-colours">${t('fscr.colours', 'Colours')}</label><select id="fsapp-colours" class="tz-select-input fsapp-select">${colours}</select></div>
            <div class="fsapp-tr"><div><span class="fsapp-label" id="fsapp-warn-label">${t('fscr.warn', 'Warnings jump to the front')}</span><span class="fsapp-small">${t('fscr.warn_note', 'A drive or backup problem stays on screen until someone looks.')}</span></div>${sw('fsapp-warn', 'fsapp-warn-label', false)}</div>
          </section>
          <section class="fsapp-card fsapp-links">
            <button type="button" class="fsapp-link" data-fsapp="fans">${t('fscr.fans_link', 'Fans: Settings › Hardware & power ›')}</button>
            <p class="fsapp-small">${t('fscr.who', 'Only administrators change the front screen. This app is listed only on machines with a front screen Kiboto can drive.')}</p>
          </section>
        </aside>
      </div>
      <div class="fsapp-pane fsapp-moved" id="fsapp-pane-light" role="tabpanel" aria-labelledby="fsapp-tab-light" data-fsapp-slot="light" hidden></div>
      <div class="fsapp-pane fsapp-moved" id="fsapp-pane-copy" role="tabpanel" aria-labelledby="fsapp-tab-copy" data-fsapp-slot="copy" hidden></div>
    </div>
  </div>`;
}

/** The mini picture of a page in the list, from the live stats: what the page leads with. */
export function miniOf(id, s = state.latestStats || {}) {
  const lcd = s.lcd || {};
  if (id === 'overview') {
    const bad = /WARN|ALERT|CRIT/i.test(String(s.status || '')) || lcd.held === 'warning';
    return {
      label: `${s.name || 'Kiboto'} · ${bad ? String(s.status || '') : t('fscr.all_good', 'All good')}`,
      value: String(s.hostname || s.ip || s.name || ''),
      tone: bad ? 'warn' : 'ok',
    };
  }
  if (id === 'drives') {
    const temps = (Array.isArray(s.disks) ? s.disks : []).map((d) => Number(d?.temp)).filter((n) => n > 0);
    const avg = temps.length ? Math.round(temps.reduce((a, b) => a + b, 0) / temps.length) : null;
    return { label: `${t('dh.drives', 'Drives')} · ${s.status || ''}`, value: avg ? `${avg} °C` : '—', tone: 'ok' };
  }
  if (id === 'network')
    return { label: t('mgmt.network_sec_title', 'Network'), value: String(s.net?.rx || '—'), tone: '' };
  if (id === 'copy') {
    const c = s.copy_state || {};
    const pct = Number(c.progress?.percent ?? c.progress?.pct);
    return {
      label: t('fscr.p_copy', 'Storage and card copies'),
      value:
        c.active && pct >= 0
          ? `${Math.round(pct)} %`
          : String(s.storage?.pct != null ? `${Math.round(s.storage.pct)} %` : '—'),
      tone: c.active ? 'warn' : '',
    };
  }
  const now = new Date();
  return {
    label: dayWords(now),
    value: document.getElementById('clock')?.textContent || '',
    tone: '',
  };
}

/** Every page in the order chosen; pages a saved order leaves out follow in their own order
 *  (front_screen.page_order: the device turns its pages in this order). */
export function pageOrder(cfg = _cfg) {
  const raw = Array.isArray(cfg?.page_order) ? cfg.page_order : [];
  /** @type {string[]} */
  const chosen = [];
  for (const p of raw) if (PAGES.includes(p) && !chosen.includes(p)) chosen.push(p);
  return [...chosen, ...PAGES.filter((p) => !chosen.includes(p))];
}

/** The pages switched off; until someone chooses, the clock page (front_screen.pages_off). */
export function pagesOff(cfg = _cfg) {
  return Array.isArray(cfg?.pages_off) ? cfg.pages_off.filter((p) => PAGES.includes(p)) : ['clock'];
}

/** The indexes of the pages that turn, in order; never empty (front_screen.shown_pages). */
export function shownPages(cfg = _cfg) {
  const off = new Set(pagesOff(cfg));
  const out = pageOrder(cfg)
    .filter((p) => !off.has(p))
    .map((p) => PAGES.indexOf(p));
  return out.length ? out : [0];
}

/** The pages in the order chosen, each with its Show switch (GET /api/screen page_order, pages_off). */
export function pageRows(cfg = _cfg) {
  const off = new Set(pagesOff(cfg));
  return pageOrder(cfg).map((id) => ({ id, on: !off.has(id) }));
}

/** The device draws its screen itself (LCD_RENDERER=pil): the app shows its frames, not the web copy. */
export function realFrame() {
  return _renderer === 'pil';
}

/** The address of the device's frame for a page (`stamp` makes each new one its own address). */
export function previewUrl(/** @type {number} */ page, /** @type {string | number} */ stamp) {
  return signedUrl(`/api/lcd/preview.png?page=${Number(page) || 0}&v=${stamp}`);
}

function frameImg(/** @type {string} */ cls) {
  const img = document.createElement('img');
  img.className = cls;
  img.width = SCREEN_W;
  img.height = SCREEN_H;
  img.alt = '';
  img.decoding = 'async';
  return img;
}

/** A page's picture in the list: the device's frame, kept and asked for again every THUMB_MS. */
export function thumbOf(/** @type {number} */ page, now = Date.now()) {
  const v = `${Math.floor(now / THUMB_MS)}.${_thumbBump}`;
  let kept = _thumbs.get(page);
  if (!kept || kept.v !== v) {
    const img = kept?.img || frameImg('fsapp-thumb');
    img.src = previewUrl(page, v);
    kept = { img, v };
    _thumbs.set(page, kept);
  }
  return kept.img;
}

/** "Showing now" as the device's frame: the page on the screen, at most once a second, at once when
 *  the page changed. With the web copy, nothing to do. */
export function drawFrame(win = _win, now = Date.now()) {
  const frame = /** @type {HTMLElement | null} */ (win?.querySelector('[data-fsapp-frame]') || null);
  if (!frame) return false;
  const real = realFrame();
  frame.classList.toggle('is-real', real);
  let img = /** @type {HTMLImageElement | null} */ (frame.querySelector('.fsapp-real'));
  if (!real) {
    img?.remove();
    return false;
  }
  putScreenBack();
  frame.style.height = '';
  if (!img) {
    img = frameImg('fsapp-real');
    frame.prepend(img);
  }
  img.alt = nowLine();
  const page = Number(state.latestStats?.lcd?.page) || 0;
  if (img.getAttribute('src') && page === _framePage && now - _frameAt < FRAME_MS) return true;
  _frameAt = now;
  _framePage = page;
  img.src = previewUrl(page, now);
  return true;
}

/** After a change of the screen's look the page list's pictures are asked for again. */
function freshThumbs() {
  _thumbBump += 1;
  _frameAt = 0;
}

function drawPages(win = _win) {
  const list = win?.querySelector('[data-fsapp-pages]');
  if (!list) return;
  const may = mayChange();
  const cur = PAGES[Number(state.latestStats?.lcd?.page) || 0];
  const drag = t('ui.drag_to_reorder', 'Drag to reorder'); // the list is drawn again with each update
  const real = realFrame();
  list.innerHTML = html`${pageRows().map(({ id, on }) => {
    let mini = html`<div class="fsapp-mini is-real" aria-hidden="true" data-fsapp-thumb="${PAGES.indexOf(id)}"></div>`;
    if (!real) {
      const m = miniOf(id);
      mini = html`<div class="fsapp-mini" aria-hidden="true"><span class="fsapp-mini-label">${m.label}</span><span class="fsapp-mini-value ${m.tone ? `is-${m.tone}` : ''}">${m.value}</span><span class="fsapp-mini-bars"><i></i><i></i><i></i></span></div>`;
    }
    // the picture shows that page on the screen now (owner 15 Dec): only a page that is on, for those who may
    const show = t('fscr.show_page', 'Show {page} on the screen now', { page: PAGE_NAME[id]() });
    return html`<li class="fsapp-pg ${on ? '' : 'is-off'} ${id === cur ? 'is-now' : ''}" data-page="${id}" draggable="${may ? 'true' : 'false'}">
      <button type="button" class="fsapp-pg-show" data-fsapp="show" data-page-n="${PAGES.indexOf(id)}" aria-label="${show}" title="${show}" ${may && on ? '' : 'disabled'}>${mini}</button>
      <div class="fsapp-pg-row">
        <button type="button" class="fsapp-grip" data-fsapp="move" aria-label="${drag}: ${PAGE_NAME[id]()}" title="${drag}" ${may ? '' : 'disabled'}>${svg(PATHS.grip)}</button>
        <div class="fsapp-pg-text"><span class="fsapp-pg-name" id="fsapp-pg-${id}">${PAGE_NAME[id]()}</span><span class="fsapp-small">${PAGE_WHAT[id]()}</span></div>
        <label class="switch fsapp-switch"><input type="checkbox" role="switch" data-fsapp-show="${id}" aria-labelledby="fsapp-pg-${id}" ${on ? 'checked' : ''} ${may ? '' : 'disabled'}><span class="toggle-slider"></span></label>
      </div></li>`;
  })}`;
  // the device's own pictures, kept between drawings (the list is drawn again with each update)
  list.querySelectorAll('[data-fsapp-thumb]').forEach((el) => {
    el.append(thumbOf(Number(/** @type {HTMLElement} */ (el).dataset.fsappThumb)));
  });
}

/** "Overview · page 1 of 4 · next page in 6 s", or what holds the screen. */
export function nowLine(s = state.latestStats || {}, cfg = _cfg) {
  const lcd = s.lcd || {};
  const page = PAGES[Number(lcd.page) || 0] || 'overview';
  const name = PAGE_NAME[page]();
  if (lcd.asleep) return `${name} · ${t('fscr.asleep', 'off while idle')}`;
  if (lcd.held === 'warning')
    return t('fscr.held_warning', '{page} · held for a warning until someone looks', { page: name });
  if (lcd.held === 'night')
    return t('fscr.held_night', '{page} · at night, until {end}', { page: name, end: cfg.night_end || '07:00' });
  const shown = Array.isArray(lcd.pages) ? lcd.pages : [0, 1, 2, 3];
  const at = shown.indexOf(Number(lcd.page) || 0) + 1;
  const where = t('fscr.page_of', '{page} · page {n} of {count}', { page: name, n: at || 1, count: shown.length });
  const secs = Number(lcd.cycle_seconds) || 0;
  const next = Number(lcd.next_in) || 0;
  if (!secs) return where;
  if (next > secs) return `${where} · ${t('jobs.status_paused', 'Paused')}`;
  return `${where} · ${t('fscr.next_in', 'next page in {s} s', { s: next })}`;
}

function drawNow(win = _win) {
  if (!win) return;
  const s = state.latestStats || {};
  const lcd = s.lcd || {};
  const now = win.querySelector('[data-fsapp-now]');
  if (now) now.textContent = nowLine(s);
  const paused = Number(lcd.next_in) > Number(lcd.cycle_seconds) && Number(lcd.cycle_seconds) > 0;
  const hold = win.querySelector('[data-fsapp="hold"]');
  if (hold) {
    hold.setAttribute('aria-pressed', String(paused));
    const key = paused ? 'transfers.resume' : 'video.pause';
    const words = paused ? t('transfers.resume', 'Resume') : t('video.pause', 'Pause');
    hold.setAttribute('data-i18n-title', key);
    hold.setAttribute('data-i18n-aria-label', key);
    hold.setAttribute('aria-label', words);
    hold.setAttribute('title', words);
    hold.innerHTML = String(svg(paused ? PATHS.play : PATHS.pause));
  }
  const pill = /** @type {HTMLElement | null} */ (win.querySelector('[data-fsapp-pill]'));
  if (pill) {
    const on = _cfg.power !== false;
    pill.classList.toggle('is-off', !on || Boolean(lcd.asleep));
    if (on && lcd.asleep) pill.textContent = `${t('cshare.screen', 'Screen')}: ${t('fscr.asleep', 'off while idle')}`;
    else
      pill.textContent = on
        ? `${t('stg.lcd_badge_on', 'Screen on')} · ${Number(_cfg.brightness ?? 100)} %`
        : `${t('cshare.screen', 'Screen')}: ${t('front.state_off', 'Off')}`;
  }
  const frame = /** @type {HTMLElement | null} */ (win.querySelector('[data-fsapp-frame]'));
  if (frame) {
    frame.classList.toggle('is-asleep', Boolean(lcd.asleep));
    frame.dataset.asleep = t('fscr.asleep', 'off while idle');
  }
  drawFrame(win);
  win.querySelectorAll('.fsapp-pg').forEach((li) => {
    const el = /** @type {HTMLElement} */ (li);
    el.classList.toggle('is-now', el.dataset.page === PAGES[Number(lcd.page) || 0]);
  });
}

function drawSettings(win = _win) {
  if (!win) return;
  const may = mayChange();
  const c = _cfg;
  const q = (/** @type {string} */ sel) => /** @type {HTMLInputElement | null} */ (win.querySelector(sel));
  const power = q('#fsapp-power');
  if (power) power.checked = c.power !== false;
  const bri = q('#fsapp-bri');
  if (bri) {
    bri.value = String(Math.max(1, Number(c.brightness ?? 100)));
    bri.disabled = !may || !_brightnessOk || c.power === false;
  }
  const val = win.querySelector('[data-fsapp-bri-val]');
  if (val) val.textContent = `${Number(c.brightness ?? 100)} %`;
  const no = /** @type {HTMLElement | null} */ (win.querySelector('[data-fsapp-bri-no]'));
  if (no) no.hidden = _brightnessOk;
  const night = q('#fsapp-night');
  if (night) night.checked = Boolean(c.night_mode);
  const nightText = win.querySelector('[data-fsapp-night-text]');
  if (nightText)
    nightText.textContent = t('fscr.night_note', '{start} to {end}, to {pct} %. The clock page shows then.', {
      start: c.night_start || '22:00',
      end: c.night_end || '07:00',
      pct: Number(c.night_brightness ?? 15),
    });
  const speed = /** @type {HTMLSelectElement | null} */ (win.querySelector('#fsapp-speed'));
  if (speed) speed.value = String(Number(c.cycle_seconds) || 0);
  const style = state.screenLayoutStyle === 'streamline' ? 'streamline' : 'classic';
  win.querySelectorAll('[data-fsapp-style]').forEach((b) => {
    const el = /** @type {HTMLButtonElement} */ (b);
    el.setAttribute('aria-checked', String(el.dataset.fsappStyle === style));
    el.disabled = !may;
  });
  const colours = /** @type {HTMLSelectElement | null} */ (win.querySelector('#fsapp-colours'));
  if (colours) colours.value = colourChoice();
  const idle = /** @type {HTMLSelectElement | null} */ (win.querySelector('#fsapp-idle'));
  if (idle) idle.value = String(IDLE.some(([v]) => v === Number(c.idle_off)) ? Number(c.idle_off) : 0);
  const warn = q('#fsapp-warn');
  if (warn) warn.checked = Boolean(c.warnings_front);
  for (const id of ['#fsapp-power', '#fsapp-night', '#fsapp-warn', '#fsapp-speed', '#fsapp-colours', '#fsapp-idle']) {
    const el = q(id);
    if (el) el.disabled = !may;
  }
  win.querySelectorAll('[data-fsapp="prev"], [data-fsapp="hold"], [data-fsapp="next"]').forEach((b) => {
    /** @type {HTMLButtonElement} */ (b).disabled = !may;
  });
}

/** What Colours shows: "Same as Appearance" while the household chose it, else the screen's theme. */
export function colourChoice(s = state.latestStats || {}, prefs = _prefs) {
  if (prefs?.lcd_theme === SAME_LOOK || s.client_preferences?.lcd_look === SAME_LOOK) return SAME_LOOK;
  const id = prefs?.lcd_theme || state.lcdTheme;
  return THEMES.includes(id) ? id : 'cyber';
}

/** With "Same as Appearance" the preview takes the colours the server sends (the first
 *  administrator's look as a screen theme and accent), as the screen itself does. */
export function followLook(s = state.latestStats || {}) {
  const p = s.client_preferences || {};
  if (p.lcd_look !== SAME_LOOK || !THEMES.includes(p.lcd_theme)) return false;
  const accent = p.lcd_custom_accent || '';
  if (p.lcd_theme === state.lcdTheme && accent === (state.lcdCustomAccent || '')) return false;
  import('./desktop-theme.js').then((m) => m.applyLcdTheme(p.lcd_theme, accent, state.lcdTextClarity));
  return true;
}

/** Saves a Colours choice: "Same as Appearance" keeps the household's own accent for later. */
export async function saveColours(/** @type {string} */ id) {
  const before = _prefs.lcd_theme;
  _prefs = { ..._prefs, lcd_theme: id };
  try {
    if (id === SAME_LOOK) {
      const got = await api.post('/api/system/client-preferences', { lcd_theme: SAME_LOOK });
      if (got?.preferences) _prefs = got.preferences;
      freshThumbs();
      return;
    }
    const accent = _prefs.lcd_custom_accent ?? state.lcdCustomAccent ?? '';
    const m = await import('./desktop-theme.js');
    m.applyLcdTheme(id, accent, state.lcdTextClarity);
    const got = await api.post('/api/system/client-preferences', {
      lcd_theme: id,
      lcd_custom_accent: accent,
      lcd_text_clarity: state.lcdTextClarity === false ? 'false' : 'true',
    });
    if (got?.preferences) _prefs = got.preferences;
    freshThumbs();
  } catch (e) {
    _prefs = { ..._prefs, lcd_theme: before };
    showToast(
      t('front.failed', "That wasn't changed: {error}", { error: /** @type {any} */ (e)?.message || '' }),
      'error'
    );
  } finally {
    drawSettings();
  }
}

async function load() {
  try {
    _cfg = (await api.get('/api/screen')) || {};
  } catch {
    _cfg = _cfg || {};
  }
  try {
    const st = await api.get('/api/lcd_status');
    _brightnessOk = st?.brightness_possible !== false;
    _renderer = typeof st?.renderer === 'string' ? st.renderer : '';
  } catch {
    /* as before: offered, and the web copy shows */
  }
  if (!realFrame()) fitScreen();
  drawSettings();
  drawPages();
  drawNow();
  try {
    _prefs = (await api.get('/api/system/client-preferences'))?.preferences || {};
    drawSettings(); // Colours: the household's saved choice ("Same as Appearance" included)
  } catch {
    /* the screen's theme on this device stands in */
  }
}

/** Saves part of the screen's settings; the switch or list goes back when the server refuses. */
export async function saveScreen(/** @type {Record<string, any>} */ part) {
  const before = { ..._cfg };
  Object.assign(_cfg, part);
  drawSettings();
  try {
    const got = await api.post('/api/screen', part);
    if (got && typeof got === 'object') _cfg = { ..._cfg, ...got };
  } catch (e) {
    _cfg = before;
    showToast(
      t('front.failed', "That wasn't changed: {error}", { error: /** @type {any} */ (e)?.message || '' }),
      'error'
    );
  }
  drawSettings();
  drawPages();
  drawNow();
}

async function lcdPage(/** @type {Record<string, any>} */ body) {
  try {
    const got = await api.post('/api/lcd/page', body);
    if (got && state.latestStats) state.latestStats.lcd = { ...(state.latestStats.lcd || {}), ...got };
    if (got && typeof got.page === 'number') /** @type {any} */ (window).switchLcdPage?.(got.page, false);
  } catch (e) {
    showToast(
      t('front.failed', "That wasn't changed: {error}", { error: /** @type {any} */ (e)?.message || '' }),
      'error'
    );
  }
  drawNow();
}

/** The page `step` away among the pages that turn. */
export function stepPage(step, lcd = state.latestStats?.lcd || {}) {
  const shown = Array.isArray(lcd.pages) && lcd.pages.length ? lcd.pages : [0, 1, 2, 3];
  const at = shown.indexOf(Number(lcd.page) || 0);
  return shown[(Math.max(0, at) + step + shown.length) % shown.length];
}

/** The order after moving `id` to where `to` is. */
export function movedOrder(order, id, to) {
  const out = order.filter((p) => p !== id);
  const i = out.indexOf(to);
  out.splice(i < 0 ? out.length : i + (order.indexOf(id) < order.indexOf(to) ? 1 : 0), 0, id);
  return out;
}

function act(/** @type {HTMLElement} */ target) {
  const btn = /** @type {HTMLElement | null} */ (target.closest('[data-fsapp]'));
  const what = btn?.dataset.fsapp;
  if (!what || /** @type {HTMLButtonElement} */ (btn).disabled) return;
  if (what === 'prev' || what === 'next') lcdPage({ page: stepPage(what === 'next' ? 1 : -1) });
  else if (what === 'show') lcdPage({ page: Number(btn.dataset.pageN) || 0 });
  else if (what === 'hold') lcdPage({ hold: btn.getAttribute('aria-pressed') !== 'true' });
  else if (what === 'fans') /** @type {any} */ (window).openManagementWindow?.('mgmt-pane-hardware-fans');
}

function onChange(/** @type {Event} */ e) {
  const el = /** @type {HTMLInputElement} */ (e.target);
  if (el.id === 'fsapp-power') saveScreen({ power: el.checked });
  else if (el.id === 'fsapp-night') saveScreen({ night_mode: el.checked });
  else if (el.id === 'fsapp-warn') saveScreen({ warnings_front: el.checked });
  else if (el.id === 'fsapp-speed')
    lcdPage({ cycle_seconds: Number(el.value) || 0 }).then(() => {
      _cfg.cycle_seconds = Number(el.value) || 0;
    });
  else if (el.id === 'fsapp-idle') saveScreen({ idle_off: Number(el.value) || 0 });
  else if (el.id === 'fsapp-colours') saveColours(el.value);
  else if (el.id === 'fsapp-bri') {
    clearTimeout(_briTimer);
    saveScreen({ brightness: Number(el.value) });
  } else if (el.dataset.fsappShow) {
    const off = pageRows()
      .filter((r) => (r.id === el.dataset.fsappShow ? !el.checked : !r.on))
      .map((r) => r.id);
    saveScreen({ pages_off: off });
  }
}

function wireDrag(win) {
  const list = win.querySelector('[data-fsapp-pages]');
  if (!list) return;
  list.addEventListener('dragstart', (e) => {
    const li = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest?.('.fsapp-pg'));
    _dragFrom = li?.dataset.page || '';
    li?.classList.add('is-dragging');
    /** @type {DragEvent} */ (e).dataTransfer?.setData('text/plain', _dragFrom);
  });
  list.addEventListener('dragover', (e) => {
    if (_dragFrom) e.preventDefault();
  });
  list.addEventListener('drop', (e) => {
    e.preventDefault();
    const li = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest?.('.fsapp-pg'));
    const to = li?.dataset.page || '';
    const from = _dragFrom;
    _dragFrom = '';
    if (from && to && from !== to)
      saveScreen({
        page_order: movedOrder(
          pageRows().map((r) => r.id),
          from,
          to
        ),
      });
    else drawPages();
  });
  list.addEventListener('dragend', () => {
    _dragFrom = '';
    list.querySelectorAll('.is-dragging').forEach((n) => n.classList.remove('is-dragging'));
  });
  // the handle moves a page with the arrow keys too
  list.addEventListener('keydown', (e) => {
    const ke = /** @type {KeyboardEvent} */ (e);
    const grip = /** @type {HTMLElement} */ (ke.target).closest?.('.fsapp-grip');
    if (!grip || !['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(ke.key)) return;
    ke.preventDefault();
    const id = /** @type {HTMLElement} */ (grip.closest('.fsapp-pg')).dataset.page || '';
    const order = pageRows().map((r) => r.id);
    const i = order.indexOf(id);
    const j = i + (ke.key === 'ArrowLeft' || ke.key === 'ArrowUp' ? -1 : 1);
    if (j < 0 || j >= order.length) return;
    saveScreen({ page_order: movedOrder(order, id, order[j]) }).then(() =>
      /** @type {HTMLElement | null} */ (win.querySelector(`.fsapp-pg[data-page="${id}"] .fsapp-grip`))?.focus()
    );
  });
}

/** Puts the live screen into the frame, scaled to its width (it goes back when the window closes). */
export function fitScreen(win = _win) {
  if (!win?.isConnected || !win.classList.contains('open')) return; // a late frame after the window closed
  if (realFrame()) {
    drawFrame(win); // the device's own frame: an image, sized by its box
    return;
  }
  const fit = /** @type {HTMLElement | null} */ (win.querySelector('[data-fsapp-fit]'));
  const screen = document.getElementById('screen');
  if (!fit || !screen) return;
  if (screen.parentElement !== fit) {
    if (!_screenHome) {
      _screenHome = document.createComment('front screen app: screen');
      screen.before(_screenHome);
    }
    fit.append(screen);
  }
  const frame = /** @type {HTMLElement} */ (fit.parentElement);
  const w = screen.offsetWidth || 640;
  const h = screen.offsetHeight || 172;
  const pad = parseFloat(getComputedStyle(frame).paddingLeft) || 0;
  const room = frame.clientWidth - 2 * pad; // the frame's width inside its padding
  const scale = room > 0 ? Math.max(0.3, Math.min(1.25, room / w)) : 1;
  fit.style.setProperty('--fsapp-scale', String(scale));
  fit.style.marginLeft = `${Math.max(0, Math.round((room - w * scale) / 2))}px`;
  frame.style.height = `${Math.round(h * scale)}px`;
}

function putScreenBack() {
  const screen = document.getElementById('screen');
  if (_screenHome && screen) _screenHome.replaceWith(screen);
  _screenHome = null;
}

/** Wires the front light and copy button controls once per page (settings.js, a lazy chunk). */
export function wireSettings() {
  return import('./settings.js').then((m) => m.initSettingsOnce()).catch(() => false);
}

/** Fills the card slot from the last stats: a phone read them before the slot was on the page. */
function showCardSlots() {
  return import('./dashboard.js').then((m) => m.updateMediaSlots(state.latestStats?.media_slots)).catch(() => {});
}

/** Moves the Hardware page's sections for a tab into the window (management-window.html). */
export async function movePanes(tab, win = _win) {
  const slot = win?.querySelector(`[data-fsapp-slot="${tab}"]`);
  if (!slot || slot.childElementCount) return false;
  // the top-bar Hardware panel shows the same sections (frontcv-c): it gives them back first
  if (document.getElementById('hw-drawer')?.querySelector('[id^="mgmt-pane-"]'))
    await import('./hardware-drawer.js').then((m) => m.closeHardwareDrawer()).catch(() => {});
  const { ensureManagementDom } = await import('../management-dom.js');
  await ensureManagementDom();
  const mgmt = await import('./management.js').catch(() => null);
  if (mgmt?.prepareHardwarePage) await Promise.resolve(mgmt.prepareHardwarePage()).catch(() => {});
  for (const id of TAB_PANES[tab] || []) {
    const pane = /** @type {HTMLElement | null} */ (document.getElementById(id));
    if (!pane || slot.contains(pane)) continue;
    const marker = document.createComment(`front screen app: ${id}`);
    pane.before(marker);
    _moved.push({ pane, marker, display: pane.style.display });
    slot.append(pane);
    pane.style.display = '';
  }
  // their switches and the card slot are wired by settings.js: the desktop loads it while idle, a
  // phone only here (frontcv-c), else they showed sample values and did nothing
  if (tab === 'copy' || tab === 'light') await wireSettings();
  if (tab === 'copy') await showCardSlots();
  if (tab === 'copy') import('./management/network.js').then((m) => m.fetchAndRenderCopyHistory()).catch(() => {});
  if (tab === 'screen') import('./lcd-splash-card.js').then((m) => m.renderLcdSplashCard()).catch(() => {});
  return true;
}

function putPanesBack() {
  for (const { pane, marker, display } of _moved) {
    marker.replaceWith(pane);
    pane.style.display = display;
  }
  _moved = [];
}

/** Shows a tab (only those this machine has). */
export function showTab(tab, win = _win) {
  if (!win) return;
  const have = tabsFor();
  const id = have.includes(tab) ? tab : 'screen';
  win.dataset.tab = id;
  win.querySelectorAll('.fsapp-tab').forEach((b) => {
    const el = /** @type {HTMLElement} */ (b);
    el.hidden = !have.includes(el.dataset.fsappTab || '');
    el.setAttribute('aria-selected', String(el.dataset.fsappTab === id));
    el.tabIndex = el.dataset.fsappTab === id ? 0 : -1;
  });
  win.querySelectorAll('.fsapp-pane').forEach((p) => {
    /** @type {HTMLElement} */ (p).hidden = p.id !== `fsapp-pane-${id}`;
  });
  if (id !== 'screen') movePanes(id, win);
  else requestAnimationFrame(() => fitScreen(win));
}

function hide(win, how) {
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = /** @type {any} */ (window).DockManager;
  if (how === 'close') {
    d?.unregister?.(DOCK_ID);
    _off?.();
    _off = null;
    putScreenBack();
    putPanesBack();
    win.remove();
    _win = null;
  } else d?.minimize?.(DOCK_ID);
}

function ensureWindow() {
  if (_win && document.body.contains(_win)) return _win;
  document.body.insertAdjacentHTML('beforeend', String(shell()));
  const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  _win = win;
  win.querySelector('[data-fsw="min"]')?.addEventListener('click', () => hide(win, 'min'));
  win.querySelector('[data-fsw="close"]')?.addEventListener('click', () => hide(win, 'close'));
  win.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    const tab = /** @type {HTMLElement | null} */ (target.closest('[data-fsapp-tab]'));
    if (tab) return showTab(tab.dataset.fsappTab || 'screen', win);
    const style = /** @type {HTMLElement | null} */ (target.closest('[data-fsapp-style]'));
    if (style && mayChange()) {
      import('./dashboard.js').then((m) => {
        m.setScreenLayoutStyle(style.dataset.fsappStyle);
        freshThumbs();
        drawSettings();
      });
      return;
    }
    act(target);
  });
  win.addEventListener('change', onChange);
  win.querySelector('#fsapp-bri')?.addEventListener('input', (e) => {
    const v = Number(/** @type {HTMLInputElement} */ (e.target).value);
    const val = win.querySelector('[data-fsapp-bri-val]');
    if (val) val.textContent = `${v} %`;
    clearTimeout(_briTimer);
    _briTimer = setTimeout(() => api.post('/api/screen', { brightness: v }).catch(() => {}), 150);
  });
  win.querySelector('.fsapp-tabs')?.addEventListener('keydown', (e) => {
    const ke = /** @type {KeyboardEvent} */ (e);
    if (!['ArrowLeft', 'ArrowRight'].includes(ke.key)) return;
    const have = tabsFor();
    const i = have.indexOf(win.dataset.tab || 'screen');
    const next = have[(i + (ke.key === 'ArrowRight' ? 1 : -1) + have.length) % have.length];
    showTab(next, win);
    /** @type {HTMLElement | null} */ (win.querySelector(`#fsapp-tab-${next}`))?.focus();
  });
  win.querySelector('[data-fsapp-more]')?.addEventListener('toggle', (e) => {
    if (/** @type {HTMLDetailsElement} */ (e.target).open) movePanes('screen', win);
  });
  wireDrag(win);
  makeDraggable(win, win.querySelector('.os-window-header'));
  win.addEventListener('mousedown', () => bringToFront(win));
  const onStats = () => {
    if (!_win || _win.classList.contains('window-minimized')) return;
    followLook();
    drawNow();
    if (!_win.querySelector('.fsapp-pg.is-dragging')) {
      const focusIn = _win.querySelector('[data-fsapp-pages]')?.contains(document.activeElement);
      if (!focusIn) drawPages();
    }
  };
  const offStats = KibotoEventBus.on('stats:updated', onStats);
  const offTheme = KibotoEventBus.on('lcd_theme:changed', () => {
    freshThumbs();
    drawSettings();
  });
  const onResize = () => fitScreen();
  window.addEventListener('resize', onResize);
  _off = () => {
    offStats?.();
    offTheme?.();
    window.removeEventListener('resize', onResize);
  };
  return win;
}

/**
 * Opens Front screen (or brings it forward), on a tab: `screen`, `light` or `copy`.
 * @param {{ tab?: string, pane?: string }} [opts] a tab, or a Hardware page section an old link named
 */
export function openFrontScreenApp(opts = {}) {
  const win = ensureWindow();
  const d = /** @type {any} */ (window).DockManager;
  if (d) {
    if (d.windows?.[DOCK_ID]?.el !== win) d.register(DOCK_ID, win, ICON, t('front.title', 'Front panel'));
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = () => hide(win, 'close');
    d.restore?.(DOCK_ID);
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  bringToFront(win);
  showTab(opts.tab || (opts.pane ? tabForPane(opts.pane) : win.dataset.tab || 'screen'), win);
  if (opts.pane && tabForPane(opts.pane) === 'screen' && /hardware-lcd/.test(opts.pane)) {
    const more = /** @type {HTMLDetailsElement | null} */ (win.querySelector('[data-fsapp-more]'));
    if (more) more.open = true;
  }
  fitScreen(win);
  load();
  if (state.latestStats) /** @type {any} */ (window).updateLcdPages?.(state.latestStats);
  return win;
}

export function _resetFrontScreenAppForTesting() {
  _off?.();
  _off = null;
  putScreenBack();
  putPanesBack();
  _win = null;
  _cfg = {};
  _brightnessOk = true;
  _prefs = {};
  _dragFrom = '';
  _renderer = '';
  _frameAt = 0;
  _framePage = -1;
  _thumbBump = 0;
  _thumbs.clear();
}
