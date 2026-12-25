/**
 * The top bar's box switcher (ADR 0030, M4): which box this page is, how the household's other boxes
 * are (the worst light, in words for screen readers), and a menu to open one of them. A box the person
 * is linked to there, that allows managing and is not paused, opens its own page in a new tab signed in
 * as the linked account there (boxes-act.js openThere; that box checks every action with its own
 * rights); any other box opens on its page in the Boxes window. A session opened from another box says
 * so in the menu.
 *
 * Shown only while Manage several boxes is on and there is a box to list, or when this session was
 * opened from another box. A pill on a desktop, a 44 px button on a phone; the menu is the app menu
 * (beside the pill on a desktop, a bottom sheet on a phone). Loaded by box-boot.js after the first paint.
 */
import '../../styles/box-switcher-lazy.css';
import { api, auth } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { openAppMenu } from '../app-menu.js';
import { mayOpen, openThere } from './boxes-act.js';

await loadTexts('boxs');

const ID = 'topbar-box-pill';
const REFRESH_MS = 60000;
const RANK = { crit: 3, warn: 2, ok: 1, plain: 0 };

let _data = null;
let _user = null;
let _timer = 0;
/** @type {(() => void) | null} */
let _onVis = null;
let _authWired = false;
let _boxes = null; // boxes-app.js, loaded once there is a box to show

/** The worst light of the other boxes: {tone, word}, or null when there is none to show. */
export function worst(cards, light) {
  let found = null;
  for (const card of cards || []) {
    const l = light(card);
    if (!found || (RANK[l.tone] ?? 0) > (RANK[found.tone] ?? 0)) found = l;
  }
  return found;
}

/** Whether the switcher shows: Manage several boxes is on with a box to list, or opened from a box. */
export function shown(data, user) {
  return Boolean(user?.opened_from) || Boolean(data?.enabled && (data.boxes || []).length);
}

/** The menu: this box first (and the box it was opened from), each other box, then the Boxes window. */
export function menuOf(data, user, { light, mayOpen, open, show }) {
  const here = data?.this?.name || '';
  const items = (data?.enabled ? data.boxes || [] : []).map((card) => {
    const word = light(card).word;
    const name = card.name || '';
    return mayOpen(card)
      ? {
          label: t('boxs.open_item', 'Open {name} ({state})', { name, state: word }),
          onClick: () => open(card),
          group: 'boxes',
          key: `open:${card.id}`,
        }
      : {
          label: t('boxs.look_item', '{name} ({state})', { name, state: word }),
          onClick: () => show(card.id),
          group: 'boxes',
          key: `look:${card.id}`,
        };
  });
  if (data?.enabled)
    items.push({ label: t('boxs.all', 'All boxes'), onClick: () => show(''), group: 'all', key: 'all' });
  return {
    title: here || t('boxs.this_box', 'This box'),
    subtitle: user?.opened_from
      ? t('boxs.opened_from', 'Opened from {name}: sensitive pages ask your password here.', {
          name: user.opened_from,
        })
      : t('boxs.this_box', 'This box'),
    items,
  };
}

function phone() {
  return document.body.classList.contains('phone-shell');
}

/** The pill (or the phone's button), made once and drawn again with each answer. */
function pill() {
  let el = /** @type {HTMLButtonElement | null} */ (document.getElementById(ID));
  if (el) return el;
  const pills = document.querySelector('.suite-telemetry-pills');
  if (!pills) return null;
  el = document.createElement('button');
  el.type = 'button';
  el.id = ID;
  el.setAttribute('aria-haspopup', 'menu');
  el.addEventListener('click', () => void openMenu());
  pills.insertBefore(el, document.getElementById('phone-alerts-btn') || pills.firstChild);
  return el;
}

function draw() {
  const show = shown(_data, _user);
  const el = show ? pill() : document.getElementById(ID);
  if (!el) return;
  el.hidden = !show;
  if (!show) return;
  const here = _data?.this?.name || t('boxs.this_box', 'This box');
  const light = _boxes && _data?.enabled ? worst(_data.boxes, _boxes.light) : null;
  el.className = phone() ? 'phone-alerts-btn bxs-pill' : 'suite-pill bxs-pill';
  el.replaceChildren();
  if (phone()) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'ic');
    svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '#i-storage');
    svg.append(use);
    el.append(svg);
  }
  if (light) {
    const dot = document.createElement('span');
    dot.className = `bxv-dot bxv-dot--${light.tone} bxs-dot`;
    dot.setAttribute('aria-hidden', 'true');
    el.append(dot);
  }
  if (!phone()) {
    const name = document.createElement('span');
    name.className = 'bxs-name';
    name.translate = false;
    name.textContent = here;
    el.append(name);
  }
  const label = light
    ? t('boxs.pill_label', 'Boxes: this is {name}. Other boxes: {state}', { name: here, state: light.word })
    : t('boxs.pill_plain', 'Boxes: this is {name}', { name: here });
  el.setAttribute('aria-label', label);
  el.title = label;
}

function _hasAuth() {
  return typeof auth?.hasToken === 'function' ? auth.hasToken() : true;
}

function _clearVisListener() {
  if (_onVis) {
    document.removeEventListener('visibilitychange', _onVis);
    _onVis = null;
  }
}

function _stopPolling() {
  window.clearTimeout(_timer);
  _timer = 0;
  _clearVisListener();
  _user = null;
  _data = null;
  draw();
}

function _wireAuthStop() {
  if (_authWired) return;
  _authWired = true;
  KibotoEventBus.on?.('auth:logout', _stopPolling);
  KibotoEventBus.on?.('auth:required', _stopPolling);
}

function _scheduleRefresh() {
  window.clearTimeout(_timer);
  _timer = 0;
  _clearVisListener();
  if (!_hasAuth() || !(shown(_data, _user) || _data?.enabled)) return;
  _timer = window.setTimeout(() => {
    _timer = 0;
    if (!_hasAuth()) return;
    if (document.hidden || document.visibilityState === 'hidden') {
      _onVis = () => {
        if (!document.hidden && document.visibilityState !== 'hidden') {
          _clearVisListener();
          if (_hasAuth()) void load();
        }
      };
      document.addEventListener('visibilitychange', _onVis);
      return;
    }
    void load();
  }, REFRESH_MS);
}

async function load() {
  window.clearTimeout(_timer);
  _timer = 0;
  _clearVisListener();
  try {
    _data = await api.get('/api/boxes');
    if (_data?.enabled && (_data.boxes || []).length && !_boxes) _boxes = await import('./boxes-app.js');
  } catch {
    /* kept as it was: the next refresh tries again */
  }
  draw();
  _scheduleRefresh();
}

async function openOne(card) {
  try {
    await openThere(card.id);
  } catch (e) {
    showToast(/** @type {any} */ (e)?.message || String(e), 'error');
  }
}

async function openMenu() {
  if (!_boxes && _data?.enabled) _boxes = await import('./boxes-app.js').catch(() => null);
  const light = _boxes?.light || (() => ({ tone: 'plain', word: '' }));
  openAppMenu(
    document.getElementById(ID),
    menuOf(_data, _user, {
      light,
      mayOpen,
      open: (card) => void openOne(card),
      show: (box) => void _boxes?.openBoxes({ box }),
    })
  );
}

/** Starts the switcher for the signed-in person (box-boot.js decides who may see it). */
export async function mountSwitcher(user) {
  _wireAuthStop();
  _user = user;
  await load();
}
