/**
 * Front panel (frontcv-a; "Front screen" until frontcv-c): the app for the small screen, the light and
 * the copy button on the front of the NAS, built to the FrontScreen board. Its dock id stays 'console'
 * and its window id 'fsapp-window', so pins, saved windows and old links still find it. One window
 * with three tabs:
 *
 * - Screen: what the screen shows now (the live screen itself, moved into the window while it is open,
 *   with previous / pause / next), the pages with a sentence each, a Show switch and drag order, and
 *   beside them the screen's on/off, brightness and night (22:00 to 07:00 at 15 %, the clock page),
 *   the page speed, the style, the colours and "Warnings jump to the front". Start-up and shutdown
 *   animation sits directly on the Screen tab above More; the screen's rarer settings (the overview's
 *   cards, a colour of your own, clock) stay under More: the Hardware page's own section, moved in.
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
 *   holds what the cards above do not: the overview's cards, your own colour and crisp text, and the
 *   clock (front-screen-lazy.css orders and hides the moved cards); start-up animation sits above More.
 *
 * - fpstyle-a: the page list became "Look": a gallery of the screen's nine looks (Cards, Big and clear and
 *   seven whole-screen ones), each tile the drawer's own picture of that look with today's readings
 *   (GET /api/lcd/preview.png?look=), the chosen one marked; the household's choice is the client
 *   preference lcd_screen_look (lcd_pil.look_of). Big and clear is also the layout's style, so the
 *   browser renderer keeps drawing it; that renderer draws Cards for the other looks, and the gallery says
 *   so on those machines. The pages stay as chips under it: on or off, the order, show one now.
 *
 * The server checks every change (POST /api/screen and /api/lcd/page need system:config); people who
 * may not change it see the same window with the controls off. Loaded the first time it opens.
 */
import { api, signedUrl } from '../api.js';
import { isSwrSame, readSwr, writeSwr } from '../app-swr.js';
import { setStateHooks, applyPendingAppState } from './dock/app-state-registry.js';
import { getLanguage, loadTexts, t } from '../i18n.js';
import { html } from '../html.js';
import { state } from '../state.js';
import { showToast } from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import { bringToFront, makeDraggable } from './dock.js';
import { ensureConsoleDom } from './dock/console-dom.js';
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
const THUMB_MS = 10000; // the gallery's pictures, every ten seconds or after a change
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
/** The screen's looks, in the gallery's order (backend/services/lcd_pil.py LOOK_IDS). */
export const LOOKS = ['cards', 'big', 'splitflap', 'retro', 'paper', 'pet', 'scope', 'horizon', 'swiss'];
/** The household's choice of look (a client preference; lcd_pil.LOOK_PREF). */
export const LOOK_PREF = 'lcd_screen_look';
const LOOK_NAME = {
  cards: () => t('apv.view_cards', 'Cards'),
  big: () => t('fscr.big', 'Big and clear'),
  splitflap: () => t('fscr.lk_splitflap', 'Split-flap board'),
  retro: () => t('fscr.lk_retro', 'Retro display'),
  paper: () => t('fscr.lk_paper', 'Morning paper'),
  pet: () => t('fscr.lk_pet', 'Pixel pet'),
  scope: () => t('fscr.lk_scope', 'Oscilloscope'),
  horizon: () => t('fscr.lk_horizon', 'Horizon'),
  swiss: () => t('fscr.lk_swiss', 'Swiss poster'),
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
let _loadSeq = 0;
let _moved = /** @type {{ pane: HTMLElement, marker: Comment, display: string }[]} */ ([]);
let _screenHome = /** @type {Comment | null} */ (null);
let _off = /** @type {(() => void) | null} */ (null);
let _briTimer = /** @type {any} */ (null);
let _dragFrom = '';
/** @type {'live' | 'night' | 'warning' | 'idle'} */
let _simMode = 'live';
export const SIM_MODES = /** @type {const} */ (['live', 'night', 'warning', 'idle']);
let _brightnessOk = true;
let _prefs = /** @type {any} */ ({}); // the household's saved screen colours (GET /api/system/client-preferences)
let _renderer = ''; // what draws the device's screen (GET /api/lcd_status): 'pil', 'chromium' or ''
let _frameAt = 0;
let _framePage = -1;
let _thumbBump = 0;
const _pics = /** @type {Map<string, { img: HTMLImageElement, v: string }>} */ (new Map());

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
      <div class="os-window-title"><svg class="ic fsapp-title-ic" aria-hidden="true"><use href="${ICON}"/></svg><span id="fsapp-title">${t('front.title', 'Front Panel')}</span></div>
      <div class="os-window-controls">${ctl('min', 'min-btn', t('window.minimize', 'Minimize'))}${ctl('close', 'close-btn', t('window.close', 'Close'))}</div>
    </div>
    <div class="fsapp-top">
      <span class="fsapp-line">${t('fscr.line', 'The small screen on the front of this Kiboto: what it shows, and when')}</span>
      <span class="fsapp-live">${svg(PATHS.check)}${t('fscr.at_once', 'Changes show on the screen at once')}</span>
      <span class="fsapp-pill" data-fsapp-pill></span>
    </div>
    <nav class="fsapp-tabs" role="tablist" aria-label="${t('front.title', 'Front Panel')}" data-i18n-aria-label="front.title">${tabButton('screen', t('cshare.screen', 'Screen'))}${tabButton('light', t('front.light', 'Front light'))}${tabButton('copy', t('hwo.tab_copy', 'Copy button'))}</nav>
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
            <div class="fsapp-sim-bar" role="group" aria-label="${t('fscr.sim_group', 'Preview mode')}" data-fsapp-sim-bar>
              <button type="button" class="fsapp-sim-pill is-active" data-fsapp-sim="live" aria-pressed="true">${t('fscr.sim_live', 'Live')}</button>
              <button type="button" class="fsapp-sim-pill" data-fsapp-sim="night" aria-pressed="false">${t('fscr.sim_night', 'Night')}</button>
              <button type="button" class="fsapp-sim-pill" data-fsapp-sim="warning" aria-pressed="false">${t('fscr.sim_warning', 'Warning')}</button>
              <button type="button" class="fsapp-sim-pill" data-fsapp-sim="idle" aria-pressed="false">${t('fscr.sim_idle', 'Idle')}</button>
            </div>
            <div class="fsapp-frame" data-fsapp-frame data-sim-mode="live"><div class="fsapp-fit" data-fsapp-fit></div><div class="fsapp-sim-overlay" data-fsapp-sim-overlay hidden></div></div>
            <p class="fsapp-foot-note">${t('fscr.real_size', 'Real size 640 × 172, no touch. What you see here is what the screen shows, live.')}</p>
          </section>
          <section class="fsapp-pages-sec" aria-labelledby="fsapp-looks-title">
            <div class="fsapp-sec-head"><h2 id="fsapp-looks-title">${t('fscr.looks', 'Look')}</h2><span class="fsapp-note">${t('fscr.looks_hint', 'Each look shows the overview cards ticked under More, in their order.')}</span></div>
            <div class="fsapp-looks" role="group" aria-labelledby="fsapp-looks-title" data-fsapp-looks></div>
            <p class="fsapp-small" data-fsapp-looks-browser hidden>${t('fscr.looks_browser', 'Here a browser draws the screen: it shows Cards for the other looks.')}</p>
            <div class="fsapp-sec-head fsapp-chips-head"><h3 id="fsapp-pages-title">${t('fscr.pages', 'Pages')}</h3><span class="fsapp-note">${t('fscr.pages_hint', 'Tick the pages to show. Drag to change the order.')}</span></div>
            <ol class="fsapp-pages" aria-labelledby="fsapp-pages-title" data-fsapp-pages></ol>
          </section>
          <div class="fsapp-splash-slot" data-fsapp-slot="splash"></div>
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

/** The address of the device's frame for a page (`stamp` makes each new one its own address), in a look
 *  when one is named (the gallery), else as the screen draws it now. */
export function previewUrl(/** @type {number} */ page, /** @type {string | number} */ stamp, look = '') {
  const as = LOOKS.includes(look) ? `&look=${look}` : '';
  return signedUrl(`/api/lcd/preview.png?page=${Number(page) || 0}${as}&v=${stamp}`);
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

/** A look's picture in the gallery: the drawer's overview in that look, kept and asked for again every
 *  THUMB_MS (and after a change of colours or cards). */
export function lookPic(/** @type {string} */ look, now = Date.now()) {
  const v = `${Math.floor(now / THUMB_MS)}.${_thumbBump}`;
  let kept = _pics.get(look);
  if (!kept || kept.v !== v) {
    const img = kept?.img || frameImg('fsapp-look-img');
    img.src = previewUrl(0, v, look);
    kept = { img, v };
    _pics.set(look, kept);
  }
  return kept.img;
}

/** The look the screen draws: a whole-screen look the household chose, else Cards or Big and clear as
 *  the layout's style says (lcd_pil.look_of). */
export function lookChoice(s = state.latestStats || {}, prefs = _prefs) {
  const chosen = prefs?.[LOOK_PREF] ?? s.client_preferences?.[LOOK_PREF];
  if (LOOKS.includes(chosen) && chosen !== 'cards' && chosen !== 'big') return chosen;
  return state.screenLayoutStyle === 'streamline' ? 'big' : 'cards';
}

/** The gallery: a tile per look with its picture, the chosen one pressed; off for those who may not change
 *  the screen; where a browser draws the screen, a line that the other looks show as Cards there. */
export function drawLooks(win = _win, now = Date.now()) {
  const box = /** @type {HTMLElement | null} */ (win?.querySelector('[data-fsapp-looks]') || null);
  if (!box || !win) return;
  if (!box.childElementCount)
    box.innerHTML = html`${LOOKS.map(
      (id) =>
        html`<button type="button" class="fsapp-look" data-fsapp-look="${id}" aria-pressed="false"><span class="fsapp-look-pic"></span><span class="fsapp-look-name">${LOOK_NAME[id]()}</span></button>`
    )}`;
  const may = mayChange();
  const cur = lookChoice();
  box.querySelectorAll('[data-fsapp-look]').forEach((b) => {
    const btn = /** @type {HTMLButtonElement} */ (b);
    const id = btn.dataset.fsappLook || '';
    btn.setAttribute('aria-pressed', String(id === cur));
    btn.disabled = !may;
    btn.title = may
      ? LOOK_NAME[id]()
      : t(
          'fscr.who',
          'Only administrators change the front screen. This app is listed only on machines with a front screen Kiboto can drive.'
        );
    const pic = lookPic(id, now);
    if (pic.parentElement !== btn.firstElementChild) btn.firstElementChild?.append(pic);
  });
  const note = /** @type {HTMLElement | null} */ (win.querySelector('[data-fsapp-looks-browser]'));
  if (note) note.hidden = _renderer !== 'chromium';
}

/** Saves the chosen look; Big and clear is the layout's style too (the browser renderer draws it), and
 *  every other look puts the style back to Cards. Goes back when the server refuses. */
export async function saveLook(/** @type {string} */ id) {
  if (!LOOKS.includes(id) || !mayChange()) return;
  const before = _prefs[LOOK_PREF];
  _prefs = { ..._prefs, [LOOK_PREF]: id };
  drawLooks();
  try {
    const got = await api.post('/api/system/client-preferences', { [LOOK_PREF]: id });
    if (got?.preferences) _prefs = got.preferences;
    const style = id === 'big' ? 'streamline' : 'classic';
    if ((state.screenLayoutStyle === 'streamline' ? 'streamline' : 'classic') !== style)
      (await import('./dashboard.js')).setScreenLayoutStyle(style);
    freshThumbs();
  } catch (e) {
    _prefs = { ..._prefs, [LOOK_PREF]: before };
    showToast(
      t('front.failed', "That wasn't changed: {error}", { error: /** @type {any} */ (e)?.message || '' }),
      'error'
    );
  } finally {
    drawLooks();
  }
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

/** After a change of the screen's colours or cards the gallery's pictures are asked for again. */
function freshThumbs() {
  _thumbBump += 1;
  _frameAt = 0;
}

function drawPages(win = _win, { force = false } = {}) {
  const list = /** @type {HTMLElement | null} */ (win?.querySelector('[data-fsapp-pages]'));
  if (!list) return;
  const may = mayChange();
  const cur = PAGES[Number(state.latestStats?.lcd?.page) || 0];
  const rows = pageRows();
  const drag = t('ui.drag_to_reorder', 'Drag to reorder');
  const sig = `${getLanguage()}|${may ? 1 : 0}|${drag}|${rows.map(({ id, on }) => `${id}:${on ? 1 : 0}:${PAGE_NAME[id]()}`).join(',')}`;
  if (!force && list.dataset.pagesSig === sig && list.childElementCount === rows.length) {
    list.querySelectorAll('.fsapp-pg').forEach((li) => {
      const item = /** @type {HTMLElement} */ (li);
      item.classList.toggle('is-now', item.dataset.page === cur);
    });
    return;
  }
  list.dataset.pagesSig = sig;
  // a chip per page (fpstyle-a): a handle to drag, its name (a button that shows that page now, only a page
  // that is on, for those who may) and its Show switch; what the page holds is the chip's tip
  list.innerHTML = html`${rows.map(({ id, on }) => {
    const show = t('fscr.show_page', 'Show {page} on the screen now', { page: PAGE_NAME[id]() });
    return html`<li class="fsapp-pg ${on ? '' : 'is-off'} ${id === cur ? 'is-now' : ''}" data-page="${id}" draggable="${may ? 'true' : 'false'}" title="${PAGE_WHAT[id]()}">
      <button type="button" class="fsapp-grip" data-fsapp="move" aria-label="${drag}: ${PAGE_NAME[id]()}" title="${drag}" ${may ? '' : 'disabled'}>${svg(PATHS.grip)}</button>
      <button type="button" class="fsapp-pg-show" data-fsapp="show" data-page-n="${PAGES.indexOf(id)}" aria-label="${show}" title="${show}" ${may && on ? '' : 'disabled'}><span class="fsapp-pg-name" id="fsapp-pg-${id}">${PAGE_NAME[id]()}</span></button>
      <label class="switch fsapp-switch"><input type="checkbox" role="switch" data-fsapp-show="${id}" aria-labelledby="fsapp-pg-${id}" ${on ? 'checked' : ''} ${may ? '' : 'disabled'}><span class="toggle-slider"></span></label></li>`;
  })}`;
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

/** Applies the selected client-side preview mode (Live / Night / Warning / Idle) without sending any alert. */
export function setPreviewSimMode(mode, win = _win) {
  const next = SIM_MODES.includes(mode) ? mode : 'live';
  _simMode = next;
  drawNow(win);
  return _simMode;
}

function simBannerText(mode, cfg = _cfg) {
  if (mode === 'night') {
    return t('fscr.sim_night_preview', 'Preview · Night mode ({start}–{end} · {pct}% brightness, clock shown)', {
      start: cfg.night_start || '22:00',
      end: cfg.night_end || '07:00',
      pct: Number(cfg.night_brightness ?? 15),
    });
  }
  if (mode === 'warning') {
    return t('fscr.sim_warning_preview', 'Preview · Warning hold (stays on screen until acknowledged)');
  }
  if (mode === 'idle') {
    return t('fscr.sim_idle_preview', 'Preview · Idle screen-off (wakes on warning, copy, or button press)');
  }
  return '';
}

function drawNow(win = _win) {
  if (!win) return;
  const s = state.latestStats || {};
  const lcd = s.lcd || {};
  const now = win.querySelector('[data-fsapp-now]');
  const nextNow = _simMode === 'live' ? nowLine(s) : simBannerText(_simMode, _cfg);
  if (now && now.textContent !== nextNow) now.textContent = nextNow;
  const paused = Number(lcd.next_in) > Number(lcd.cycle_seconds) && Number(lcd.cycle_seconds) > 0;
  const hold = /** @type {HTMLElement | null} */ (win.querySelector('[data-fsapp="hold"]'));
  if (hold) {
    const words = paused ? t('transfers.resume', 'Resume') : t('video.pause', 'Pause');
    const holdSig = `${paused ? 1 : 0}|${words}`;
    if (hold.dataset.holdSig !== holdSig || !hold.firstElementChild) {
      hold.dataset.holdSig = holdSig;
      hold.setAttribute('aria-pressed', String(paused));
      const key = paused ? 'transfers.resume' : 'video.pause';
      hold.setAttribute('data-i18n-title', key);
      hold.setAttribute('data-i18n-aria-label', key);
      hold.setAttribute('aria-label', words);
      hold.setAttribute('title', words);
      hold.innerHTML = String(svg(paused ? PATHS.play : PATHS.pause));
    }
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
  win.querySelectorAll('[data-fsapp-sim]').forEach((b) => {
    const btn = /** @type {HTMLButtonElement} */ (b);
    const active = btn.dataset.fsappSim === _simMode;
    btn.classList.toggle('is-active', active);
    btn.setAttribute('aria-pressed', String(active));
  });
  const frame = /** @type {HTMLElement | null} */ (win.querySelector('[data-fsapp-frame]'));
  if (frame) {
    const simIdle = _simMode === 'idle';
    const simNight = _simMode === 'night';
    const simWarn = _simMode === 'warning';
    frame.dataset.simMode = _simMode;
    frame.classList.toggle('is-asleep', simIdle || (_simMode === 'live' && Boolean(lcd.asleep)));
    frame.classList.toggle('is-sim-night', simNight);
    frame.classList.toggle('is-sim-warning', simWarn);
    frame.classList.toggle('is-sim-idle', simIdle);
    frame.dataset.asleep = t('fscr.asleep', 'off while idle');
    const overlay = /** @type {HTMLElement | null} */ (frame.querySelector('[data-fsapp-sim-overlay]'));
    if (overlay) {
      if (simNight) {
        overlay.hidden = false;
        overlay.innerHTML = String(
          html`<span class="fsapp-sim-badge">${t('fscr.sim_night', 'Night')} · ${Number(_cfg.night_brightness ?? 15)}%</span>
            <span class="fsapp-sim-clock">02:15</span>
            <span class="fsapp-sim-sub">${_cfg.night_start || '22:00'} – ${_cfg.night_end || '07:00'}</span>`
        );
      } else if (simWarn) {
        overlay.hidden = false;
        overlay.innerHTML = String(
          html`<span class="fsapp-sim-badge is-warn">${t('fscr.sim_warning_tag', 'Warning hold')}</span>
            <span class="fsapp-sim-warn-title">${t('fscr.sim_warning_sample', 'Drive temperature high · Bay 2 (54 °C)')}</span>
            <span class="fsapp-sim-sub">${t('fscr.sim_preview_only', 'Preview only — no real alert triggered')}</span>`
        );
      } else {
        overlay.hidden = true;
        overlay.innerHTML = '';
      }
    }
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

function applyFrontCache(cached) {
  if (!cached || typeof cached !== 'object') return false;
  const cfg = cached.cfg && typeof cached.cfg === 'object' ? cached.cfg : cached;
  if (cfg && typeof cfg === 'object') _cfg = cfg;
  if (cached.lcd_status && typeof cached.lcd_status === 'object') {
    _brightnessOk = cached.lcd_status.brightness_possible !== false;
    _renderer = typeof cached.lcd_status.renderer === 'string' ? cached.lcd_status.renderer : '';
  }
  if (cached.prefs && typeof cached.prefs === 'object') _prefs = cached.prefs;
  return true;
}

async function load() {
  const seq = ++_loadSeq;
  const prevSnap = { cfg: _cfg, brightnessOk: _brightnessOk, renderer: _renderer, prefs: _prefs };
  const [cfgRes, stRes, prefsRes] = await Promise.allSettled([
    api.get('/api/screen'),
    api.get('/api/lcd_status'),
    api.get('/api/system/client-preferences'),
  ]);
  if (seq !== _loadSeq || !_win) return;
  const authErr = [cfgRes, stRes, prefsRes].find(
    (r) => r.status === 'rejected' && [401, 403].includes(Number(r.reason?.status || 0))
  );
  if (authErr && authErr.status === 'rejected') {
    _cfg = {};
    _prefs = {};
    drawSettings();
    drawLooks();
    drawPages();
    drawNow();
    showToast(t('front.failed', "That wasn't changed: {error}", { error: authErr.reason?.message || '' }), 'error');
    return;
  }
  if (cfgRes.status === 'fulfilled') _cfg = cfgRes.value || {};
  else _cfg = _cfg || {};
  let lcdStatus = null;
  if (stRes.status === 'fulfilled' && stRes.value) {
    lcdStatus = stRes.value;
    _brightnessOk = lcdStatus.brightness_possible !== false;
    _renderer = typeof lcdStatus.renderer === 'string' ? lcdStatus.renderer : '';
  }
  if (prefsRes.status === 'fulfilled') {
    _prefs = prefsRes.value?.preferences || {};
  }
  if (!realFrame()) {
    if (!document.getElementById('screen')) await ensureConsoleDom().catch(() => {});
    if (seq !== _loadSeq || !_win) return;
    fitScreen();
  }
  const nextSnap = { cfg: _cfg, brightnessOk: _brightnessOk, renderer: _renderer, prefs: _prefs };
  if (cfgRes.status === 'fulfilled') {
    writeSwr('front:screen', { cfg: _cfg, lcd_status: lcdStatus, prefs: _prefs });
  }
  if (!isSwrSame(prevSnap, nextSnap) || !_win.querySelector('.fsapp-look')) {
    drawSettings();
    drawLooks();
    drawPages();
    drawNow();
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
  drawPages(_win, { force: true });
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
    else drawPages(_win, { force: true });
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
  if (!fit) return;
  const screen = document.getElementById('screen');
  if (!screen) {
    ensureConsoleDom()
      .then(() => fitScreen(win))
      .catch(() => {});
    return;
  }
  if (screen.parentElement !== fit) {
    if (!_screenHome) {
      _screenHome = document.createComment('front screen app: screen');
      screen.before(_screenHome);
    }
    fit.append(screen);
    if (state.latestStats) /** @type {any} */ (window).applyStats?.(state.latestStats, { force: true });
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

/** Moves Start-up and shutdown animation onto the main Screen tab above More (restored on close). */
export async function mountSplashCard(win = _win) {
  const slot = win?.querySelector('[data-fsapp-slot="splash"]');
  if (!slot || slot.childElementCount) return false;
  if (document.getElementById('hw-drawer')?.querySelector('#lcd-splash-card'))
    await import('./hardware-drawer.js').then((m) => m.closeHardwareDrawer()).catch(() => {});
  if (!slot.isConnected || win !== _win) return false;
  if (!document.getElementById('lcd-splash-card')) {
    const { ensureManagementDom } = await import('../management-dom.js');
    await ensureManagementDom();
  }
  if (!slot.isConnected || win !== _win || slot.childElementCount) return false;
  const card = /** @type {HTMLElement | null} */ (document.getElementById('lcd-splash-card'));
  if (!card || slot.contains(card)) return false;
  const marker = document.createComment('front screen app: lcd-splash-card');
  card.before(marker);
  _moved.push({ pane: card, marker, display: card.style.display });
  slot.append(card);
  card.style.display = '';
  import('./lcd-splash-card.js').then((m) => m.renderLcdSplashCard(card)).catch(() => {});
  return true;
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
  if (tab === 'screen') await mountSplashCard(win);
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
  return true;
}

function putPanesBack() {
  for (const { pane, marker, display } of [..._moved].reverse()) {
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
  else {
    mountSplashCard(win);
    requestAnimationFrame(() => fitScreen(win));
  }
}

function hide(win, how) {
  /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.(WIN_ID);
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
    _simMode = 'live';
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
    const sim = /** @type {HTMLButtonElement | null} */ (target.closest('[data-fsapp-sim]'));
    if (sim) return void setPreviewSimMode(sim.dataset.fsappSim || 'live', win);
    const look = /** @type {HTMLButtonElement | null} */ (target.closest('[data-fsapp-look]'));
    if (look) {
      if (!look.disabled) saveLook(look.dataset.fsappLook || '');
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
  makeDraggable(win, win.querySelector('.os-window-header'), DOCK_ID);
  win.addEventListener('mousedown', () => bringToFront(win));
  const onStats = () => {
    if (!_win || _win.classList.contains('window-minimized')) return;
    followLook();
    drawNow();
    drawLooks();
    if (!_win.querySelector('.fsapp-pg.is-dragging')) {
      const focusIn = _win.querySelector('[data-fsapp-pages]')?.contains(document.activeElement);
      if (!focusIn) drawPages();
    }
  };
  const offStats = KibotoEventBus.on('stats:updated', onStats);
  const offTheme = KibotoEventBus.on('lcd_theme:changed', () => {
    freshThumbs();
    drawSettings();
    drawLooks();
  });
  // Big and clear set elsewhere (Settings' style): the gallery's pictures and mark follow
  const offCards = KibotoEventBus.on('screen:layout_style_changed', () => {
    freshThumbs();
    drawLooks();
  });
  const onResize = () => fitScreen();
  window.addEventListener('resize', onResize);
  _off = () => {
    offStats?.();
    offTheme?.();
    offCards?.();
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
  if (document.body?.classList.contains('phone-shell')) {
    /** @type {any} */ (window).kibotoPhoneShell?.setHeader?.({
      pageId: WIN_ID,
      title: t('front.title', 'Front Panel'),
    });
  }
  const d = /** @type {any} */ (window).DockManager;
  if (d) {
    if (d.windows?.[DOCK_ID]?.el !== win) d.register(DOCK_ID, win, ICON, t('front.title', 'Front Panel'));
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = () => hide(win, 'close');
    d.restore?.(DOCK_ID);
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  bringToFront(win);
  showTab(opts.tab || (opts.pane ? tabForPane(opts.pane) : win.dataset.tab || 'screen'), win);
  if (!opts.tab && !opts.pane) applyPendingAppState(DOCK_ID);
  if (opts.pane && tabForPane(opts.pane) === 'screen' && /hardware-lcd/.test(opts.pane)) {
    const more = /** @type {HTMLDetailsElement | null} */ (win.querySelector('[data-fsapp-more]'));
    if (more) more.open = true;
  }
  const cached = readSwr('front:screen')?.data;
  if (applyFrontCache(cached)) {
    drawSettings(win);
    drawLooks(win);
    drawPages(win);
    drawNow(win);
  }
  fitScreen(win);
  load();
  if (state.latestStats) {
    /** @type {any} */ (window).applyStats?.(state.latestStats, { force: true });
    /** @type {any} */ (window).updateLcdPages?.(state.latestStats);
  }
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
  _pics.clear();
}
setStateHooks(DOCK_ID, {
  serializeState: () => ({
    v: 1,
    tab: String(_win?.dataset?.tab || 'screen'),
  }),
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    if (_win && typeof snap.tab === 'string' && snap.tab) {
      showTab(snap.tab, _win);
    }
  },
});
