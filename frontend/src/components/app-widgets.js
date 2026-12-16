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
 */
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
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

const heightOf = (pick, w) => SIZES[w.sizes.includes(pick.s) ? pick.s : w.sizes[0]] || SIZES.small;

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
  if (f.dataset.src === w.url) return;
  f.dataset.src = w.url;
  const look = doc.body?.classList.contains('theme-light') ? 'light' : 'dark';
  f.src = `${w.url}?kb_theme=${look}&kb_lang=${encodeURIComponent(doc.documentElement.lang || 'en')}`;
}

let _renew = null;
let _turn = 0; // only the newest drawing applies its answer

/**
 * Draws the widgets the person picked (config.apps: [{k, app, id, s}]) that they may still see,
 * takes away the cards of the others and keeps what was drawn for the next refresh. Without an
 * answer from the server the cards stay as they are.
 */
export async function drawAppWidgets(config, doc = document) {
  const picked = Array.isArray(config?.apps) ? config.apps : [];
  const turn = ++_turn;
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
    const h = heightOf(pick, w);
    let card = doc.getElementById(PREFIX + pick.k);
    if (!card) card = box.appendChild(appBox(doc, { k: pick.k, t: w.title, h }));
    card.querySelector('.widget-title').textContent = w.title;
    const frame = /** @type {HTMLElement} */ (card.querySelector('.aw-frame'));
    frame.style.height = `${h}px`;
    setFrame(doc, frame, w, w.title);
    kept.push({ k: pick.k, t: w.title, h });
  }
  box.querySelectorAll('.app-widget').forEach((el) => {
    if (!kept.some((k) => PREFIX + k.k === el.id)) el.remove();
  });
  KibotoEventBus.emit('boot:apps', kept);
  clearTimeout(_renew);
  if (kept.length) _renew = setTimeout(() => drawAppWidgets(config, doc), RENEW_MS);
}

/** The "Widgets from apps" card in Settings › Desktop and Start › Widgets, under the list of widgets. */
export async function renderAppWidgetPicker(doc, config, save) {
  const list = doc.getElementById('widget-sortable-list');
  const under = list?.closest('.drawer-card');
  if (!under) return;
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
  card.innerHTML = html`
    <div class="wdg-fs135-bold-strong-2" id="aw-title">${t('aw.title', 'Widgets from apps')}</div>
    <div class="wdg-xs-muted-2">
      ${t('aw.desc', 'Cards that your apps offer. Each one runs apart from Kiboto and never gets your sign-in.')}
    </div>
    <div class="aw-list" role="group" aria-labelledby="aw-title">
      ${
        widgets.length
          ? widgets.map((w) => {
              const k = widgetKey(w.app, w.id);
              return html`<label class="aw-row">
              <input type="checkbox" data-aw-pick="${k}" ${on.has(k) ? 'checked' : ''} />
              <span class="aw-name">${w.title}</span>
              <span class="aw-app">${w.app}</span>
            </label>`;
            })
          : html`<div class="wdg-xs-muted">${t('aw.none', 'No app offers you a widget yet.')}</div>`
      }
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
  card.querySelectorAll('[data-aw-pick]').forEach((el) => {
    const input = /** @type {HTMLInputElement} */ (el);
    input.addEventListener('change', () => {
      const k = input.dataset.awPick;
      const w = widgets.find((x) => widgetKey(x.app, x.id) === k);
      const rest = picked.filter((p) => p.k !== k);
      save({ apps: input.checked && w ? [...rest, { k, app: w.app, id: w.id, s: w.sizes[0] }] : rest });
    });
  });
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
      await renderAppWidgetPicker(doc, config, save);
      drawAppWidgets(config, doc);
    });
  });
}
