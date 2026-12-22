/**
 * Desktop widgets that apps offer (mkt-o). An app's catalog entry names small pages it serves; an
 * administrator allows the app (off for every app until then); people who may open the app add its
 * widgets in Settings › Desktop and Start, under Widgets.
 *
 * Each widget is an iframe with sandbox="allow-scripts" and nothing more, so the app's page runs in
 * an origin of its own: it can't read this page, its storage or its cookies, open windows, send
 * forms or move the desktop. Its address is Kiboto's (/api/app-widgets/f/<token>/...), signed for
 * this person and app; the session never goes to the app (backend/services/app_widgets.py).
 *
 * The frame's address carries kb_theme (dark or light) and kb_lang: a page that sets its own
 * color-scheme to kb_theme is drawn on the card's glass; any other gets the browser's opaque
 * backdrop, so its words stay readable.
 *
 * A refresh must not move the desktop (instant refresh): the cards drawn last time are put in
 * before the first paint by boot-hints.js (the 'apps' hint this module keeps through boot:apps),
 * each with its title and its frame's height; the frame is a number area (data-live), the only
 * part that changes when the app's page comes in. appBox() here and in boot-hints.js draw the same.
 *
 * In Settings each widget offered is a row of the widget list itself (widgets-1): it can stand among
 * the built-in ones (config.order names it app-<key>), with the sizes its app offers (config.sizes),
 * and its title is the catalog entry's words for it in the language shown when the entry has them.
 */
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { html } from '../html.js';
import { getLanguage, t } from '../i18n.js';
import { showToast } from '../toast.js';
import { placeWidgets } from './widget-names.js';
import '../styles/app-widgets-lazy.css'; // tokens only

/** The frame's height per size, as the server's app_widgets.SIZES. */
export const SIZES = { small: 96, medium: 176 };
const RENEW_MS = 3 * 3600 * 1000; // the frame's address is good for 6 h
const PREFIX = 'widget-app-';

/** The card's key: app and widget, in characters an element id and the kept hint take. */
export const widgetKey = (app, id) => `${app}--${id}`.replace(/[^\w-]/g, '_');

/** The card with its title and its frame's room, as boot-hints.js draws it before the first paint. */
export function appBox(doc, a) {
  const el = doc.createElement('div');
  el.className = 'desktop-widget app-widget';
  el.id = `${PREFIX}${a.k}`;
  const head = el.appendChild(doc.createElement('div'));
  head.className = 'widget-header';
  const title = head.appendChild(doc.createElement('span'));
  title.className = 'widget-title';
  title.textContent = String(a.t || '');
  const frame = el.appendChild(doc.createElement('div'));
  frame.className = 'aw-frame';
  frame.dataset.live = '';
  frame.style.height = `${a.h > 0 && a.h < 400 ? a.h : SIZES.small}px`;
  return el;
}

/** A widget's title in the language shown: the catalog entry's words for it when it has them, else its own. */
export function titleOf(w, lang = getLanguage()) {
  const own = w?.titles && typeof w.titles === 'object' ? w.titles[lang] : '';
  return typeof own === 'string' && own.trim() ? own.trim() : String(w?.title || '');
}

/** The size the person picked (Settings' size picker, else the size kept when it was added), if the app offers it. */
function sizeOf(config, pick, w) {
  const picked = config?.sizes?.[`app-${pick.k}`] ?? pick.s;
  return w.sizes.includes(picked) ? picked : w.sizes[0];
}
const heightOf = (config, pick, w) => SIZES[sizeOf(config, pick, w)] || SIZES.small;

/** The sandboxed frame of a widget, at its address with the look and language of the desktop. */
function setFrame(doc, frame, w, title) {
  let f = /** @type {HTMLIFrameElement | null} */ (frame.querySelector('iframe'));
  if (!f) {
    f = doc.createElement('iframe');
    f.setAttribute('sandbox', 'allow-scripts');
    f.setAttribute('referrerpolicy', 'no-referrer');
    f.tabIndex = -1; // a card to look at; the app itself is opened from Apps
    frame.appendChild(f);
  }
  f.title = t('aw.frame_title', '{title} from {app}', { title, app: w.app });
  // a new look or language loads the page again with it (it used to keep the first one: a page that
  // follows kb_theme then stood as an opaque box on the other mode's desktop)
  const src = `${w.url}?kb_theme=${lookOf(doc)}&kb_lang=${encodeURIComponent(doc.documentElement.lang || 'en')}`;
  if (f.dataset.src === src) return;
  f.dataset.src = src;
  f.src = src;
}

const lookOf = (doc) => (doc.body?.classList.contains('theme-light') ? 'light' : 'dark');
let _look = '';
let _watching = false;
/** Draws the cards again when the desktop turns light or dark (Look has no event for it). */
function watchLook(doc) {
  if (_watching || typeof MutationObserver === 'undefined' || !doc.body) return;
  _watching = true;
  _look = lookOf(doc);
  new MutationObserver(() => {
    const now = lookOf(doc);
    if (now === _look) return;
    _look = now;
    if (_drawn?.apps?.length) drawAppWidgets(_drawn, doc);
  }).observe(doc.body, { attributes: true, attributeFilter: ['class'] });
}

let _renew = null;
let _turn = 0; // only the newest drawing applies its answer
let _drawn = null; // the person's choice last drawn: drawn again in a new language

globalThis.addEventListener?.('kiboto:lang-changed', () => {
  if (_drawn?.apps?.length) drawAppWidgets(_drawn);
  // and their rows in Settings, when it is open
  for (const w of _picker.widgets) {
    const k = widgetKey(w.app, w.id);
    const row = document.querySelector(`#widget-sortable-list .aw-item[data-widget-id="app-${k}"]`);
    if (!row) continue;
    row.querySelector('.wdg-xs-bold-strong').textContent = titleOf(w);
    row.querySelector('.aw-from').textContent = t('wdgsz.from_app', 'From {app}', { app: w.app });
  }
});

/**
 * Draws the widgets the person picked (config.apps: [{k, app, id, s}]) that they may still see,
 * takes away the cards of the others and keeps what was drawn for the next refresh. Without an
 * answer from the server the cards stay as they are.
 */
export async function drawAppWidgets(config, doc = document) {
  const picked = Array.isArray(config?.apps) ? config.apps : [];
  const turn = ++_turn;
  _drawn = config;
  watchLook(doc);
  let answer;
  try {
    answer = await api.get('/api/app-widgets');
  } catch {
    return;
  }
  const box = doc.getElementById('desktop-widgets-container');
  if (!box || turn !== _turn) return;
  const offers = new Map((answer?.widgets || []).map((w) => [widgetKey(w.app, w.id), w]));
  const kept = [];
  for (const pick of picked) {
    const w = offers.get(pick?.k);
    if (!w || kept.some((k) => k.k === pick.k)) continue;
    const h = heightOf(config, pick, w);
    const title = titleOf(w);
    let card = doc.getElementById(PREFIX + pick.k);
    if (!card) card = box.appendChild(appBox(doc, { k: pick.k, t: title, h }));
    card.querySelector('.widget-title').textContent = title;
    const frame = /** @type {HTMLElement} */ (card.querySelector('.aw-frame'));
    frame.style.height = `${h}px`;
    setFrame(doc, frame, w, title);
    kept.push({ k: pick.k, t: title, h });
  }
  box.querySelectorAll('.app-widget').forEach((el) => {
    if (!kept.some((k) => PREFIX + k.k === el.id)) el.remove();
  });
  placeWidgets(box, config?.order); // where the person put them among the built-in ones
  KibotoEventBus.emit('boot:apps', kept);
  clearTimeout(_renew);
  if (kept.length) _renew = setTimeout(() => drawAppWidgets(config, doc), RENEW_MS);
}

const DOTS =
  '<svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor"><circle cx="9" cy="6" r="1.5"/>' +
  '<circle cx="15" cy="6" r="1.5"/><circle cx="9" cy="12" r="1.5"/><circle cx="15" cy="12" r="1.5"/>' +
  '<circle cx="9" cy="18" r="1.5"/><circle cx="15" cy="18" r="1.5"/></svg>';

/** What the rows' switches act on: the newest answer and the person's choice (rows outlive a drawing). */
const _picker = { widgets: [], config: {}, save: (_c) => {} };

/** An app widget's row in the widget list: like a built-in one's, with the app's name under the title. */
function appRow(doc, k) {
  const row = doc.createElement('div');
  row.className = 'widget-sortable-item aw-item';
  row.dataset.widgetId = `app-${k}`;
  row.draggable = true;
  row.innerHTML = html`<div class="widget-sortable-left">
      <div class="widget-drag-handle" title="${t('ui.drag_to_reorder', 'Drag to reorder')}" aria-hidden="true"></div>
      <span class="wdg-fs18" aria-hidden="true">🧩</span>
      <div>
        <div class="wdg-xs-bold-strong" id="aw-l-${k}"></div>
        <div class="wdg-xs-muted-3 aw-from"></div>
      </div>
    </div>
    <input class="wdg-size-3" type="checkbox" data-aw-pick="${k}" aria-labelledby="aw-l-${k}" />`;
  row.querySelector('.widget-drag-handle').innerHTML = DOTS;
  const input = /** @type {HTMLInputElement} */ (row.querySelector('[data-aw-pick]'));
  input.addEventListener('change', () => {
    const w = _picker.widgets.find((x) => widgetKey(x.app, x.id) === k);
    const picked = Array.isArray(_picker.config.apps) ? _picker.config.apps : [];
    const rest = picked.filter((p) => p.k !== k);
    _picker.save({ apps: input.checked && w ? [...rest, { k, app: w.app, id: w.id, s: w.sizes[0] }] : rest });
  });
  return row;
}

/**
 * The widgets apps offer this person, as rows of the widget list in Settings › Desktop and Start ›
 * Widgets (in the person's order, with their size pickers: addControls), and the "Widgets from apps"
 * card under the list: what they are and, for administrators, which apps may offer them.
 */
export async function renderAppWidgetPicker(doc, config, save, addControls = (_l) => {}) {
  const list = doc.getElementById('widget-sortable-list');
  const under = list?.closest('.drawer-card');
  if (!list || !under) return;
  let card = doc.getElementById('aw-card');
  if (!card) {
    card = doc.createElement('div');
    card.id = 'aw-card';
    card.className = 'drawer-card wdg-box aw-card';
    under.after(card);
  }
  let answer;
  try {
    answer = await api.get('/api/app-widgets');
  } catch {
    answer = { widgets: [], offered: [] };
  }
  const picked = Array.isArray(config.apps) ? config.apps : [];
  const on = new Set(picked.map((p) => p.k));
  const widgets = answer?.widgets || [];
  const offered = answer?.offered || [];
  Object.assign(_picker, { widgets, config, save });
  const keys = new Set();
  for (const w of widgets) {
    const k = widgetKey(w.app, w.id);
    if (keys.has(k)) continue;
    keys.add(k);
    const row = list.querySelector(`.aw-item[data-widget-id="app-${k}"]`) || list.appendChild(appRow(doc, k));
    row.dataset.sizes = (w.sizes || []).join(',');
    row.querySelector('.wdg-xs-bold-strong').textContent = titleOf(w);
    row.querySelector('.aw-from').textContent = t('wdgsz.from_app', 'From {app}', { app: w.app });
    /** @type {HTMLInputElement} */ (row.querySelector('[data-aw-pick]')).checked = on.has(k);
  }
  list.querySelectorAll('.aw-item').forEach((el) => {
    if (!keys.has(String(/** @type {HTMLElement} */ (el).dataset.widgetId).slice(4))) el.remove();
  });
  placeWidgets(list, config.order);
  addControls(list);
  card.innerHTML = html`
    <div class="wdg-fs135-bold-strong-2" id="aw-title">${t('aw.title', 'Widgets from apps')}</div>
    <div class="wdg-xs-muted-2">
      ${t('aw.desc', 'Cards that your apps offer. Each one runs apart from Kiboto and never gets your sign-in.')}
    </div>
    <div class="aw-list" role="group" aria-labelledby="aw-title">
      <div class="wdg-xs-muted">
        ${
          widgets.length
            ? t('wdgsz.in_list', "They are in the list above, with the app's name under each.")
            : t('aw.none', 'No app offers you a widget yet.')
        }
      </div>
    </div>
    ${
      offered.length
        ? html`<div class="aw-admin">
          <div class="wdg-xs-bold-muted">${t('aw.allow_title', 'Apps that may offer widgets')}</div>
          <div class="wdg-xs-muted">
            ${t('aw.allow_desc', 'Off until you allow an app. Only people who may open the app can add its widgets.')}
          </div>
          ${offered.map(
            (o) => html`<label class="aw-row">
              <input type="checkbox" data-aw-allow="${o.app}" ${o.allowed ? 'checked' : ''} />
              <span class="aw-name">${o.app}</span>
              <span class="aw-app">${o.widgets.join(', ')}</span>
            </label>`
          )}
        </div>`
        : ''
    }
  `;
  card.querySelectorAll('[data-aw-allow]').forEach((el) => {
    const input = /** @type {HTMLInputElement} */ (el);
    input.addEventListener('change', async () => {
      const app = input.dataset.awAllow || '';
      try {
        await api.put(`/api/app-widgets/allowed/${encodeURIComponent(app)}`, { allowed: input.checked });
      } catch (e) {
        input.checked = !input.checked;
        showToast(e?.message || t('aw.allow_failed', 'That did not work. Try again.'), 'error');
        return;
      }
      await renderAppWidgetPicker(doc, config, save, addControls);
      drawAppWidgets(config, doc);
    });
  });
}
