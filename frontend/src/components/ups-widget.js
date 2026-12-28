/**
 * The desktop's UPS widget: what the UPS says, and only that. With no UPS it says so and leads to
 * where one is set up; it never says "online" or shows a battery nobody reported (ups-reading.js).
 */
import { KibotoEventBus } from '../event-bus.js';
import { getLanguage, languagePartial, t } from '../i18n.js';
import { html } from '../html.js';
import { canOpen, currentUser } from '../route-access.js';
import { upsReading } from '../ups-reading.js';

const DASH = '—';
const num = (v) => (v === null || v === undefined || v === '' || !Number.isFinite(Number(v)) ? null : Number(v));

function badgeWord(state) {
  if (state === 'none') return t('upx.no_ups_short', 'No UPS');
  if (state === 'unreadable' || state === 'unreachable') return t('upx.no_reading', 'No reading');
  return state === 'battery' ? t('wid.ups_on_batt', 'ON BATT') : t('wid.ups_online', 'ONLINE');
}

let _told = '';

/** The start-up hints keep how the widget stands, so a refresh has it from the first frame (boot-hints.js). */
function tell(user, e) {
  const key = JSON.stringify([user?.id, getLanguage(), e]);
  if (!user || key === _told) return;
  _told = key;
  KibotoEventBus.emit('boot:ups', e);
}

/** The whole card is a button to Power, but not around another one: a screen reader finds only the outer.
 *  With "Set up a UPS" in it, that is the button, and the card only takes the mouse's click. */
export function upsCardRole(card) {
  if (card.querySelector('[data-ups-setup]')) {
    card.removeAttribute('role');
    card.removeAttribute('tabindex');
  } else if (card.dataset.boundClick) {
    card.setAttribute('role', 'button');
    card.setAttribute('tabindex', '0');
  }
}

/** With nothing to read: one line for why, and the way to Power for whoever may open it.
 *  @returns {{line: string, act: string}} */
function drawEmpty(card, state) {
  let box = /** @type {HTMLElement | null} */ (card.querySelector('.ups-w-empty'));
  if (!box) {
    box = document.createElement('div');
    box.className = 'ups-w-empty';
    card.append(box);
  }
  const line =
    state === 'none'
      ? t('pwr.w_none', 'No battery backup')
      : state === 'unreachable'
        ? t('upx.say_unreachable', 'Kiboto cannot reach your UPS. Check its cable or connection.')
        : t('upx.say_unreadable', 'A UPS was found, but Kiboto cannot read it.');
  const act = state === 'none' ? t('upx.setup_ups', 'Set up a UPS') : t('ui.click_to_open_power_battery', 'Open Power');
  const user = currentUser();
  // until the account is known, the button the start-up hints drew for this person stays
  const may = user ? canOpen('power', user) : Boolean(box.querySelector('[data-ups-setup]'));
  const said = { line, act: may ? act : '' };
  const key = `${line}|${said.act}`;
  box.onclick = (e) => {
    if (/** @type {HTMLElement} */ (e.target).closest('[data-ups-setup]'))
      /** @type {any} */ (window).openManagementWindow?.('mgmt-sec-ups');
  };
  if (box.dataset.key === key) return said; // the readings come every few seconds: a focused button stays
  box.dataset.key = key;
  box.innerHTML = String(
    html`<span class="ups-w-line">${line}</span>${
      may ? html`<button type="button" class="btn-pill-toggle is-small" data-ups-setup>${act}</button>` : ''
    }`
  );
  return said;
}

/** Draws one reading (stats.ups) into the widget. */
export function drawUpsWidget(ups, doc = document) {
  const card = doc.getElementById('widget-ups-gauge');
  if (!card || !ups) return null;
  const el = (id) => doc.getElementById(id);
  const state = upsReading(ups);
  const empty = state !== 'battery' && state !== 'mains';
  // the words the start-up hints put in stay until the language is in full (else English for a moment)
  if (card.dataset.ups !== state || !languagePartial()) {
    card.dataset.ups = state; // its colour too (26-desktop-widgets.css)
    const badge = el('w-ups-badge');
    if (badge) badge.textContent = badgeWord(state);
    const said = empty ? drawEmpty(card, state) : { line: '', act: '' };
    if (!empty) card.querySelector('.ups-w-empty')?.remove();
    upsCardRole(card);
    if (!languagePartial()) tell(currentUser(), { state, badge: badgeWord(state), ...said });
  }

  const charge = empty ? null : num(ups.battery_charge_pct); // unknown is not 100 % (SET-15)
  const watts = empty ? null : num(ups.power_watts);
  const load = empty ? null : num(ups.load_pct);
  const minutes = empty ? null : num(ups.time_left_min);
  const set = (id, text) => {
    const node = el(id);
    if (node) node.textContent = text;
  };
  set('w-ups-battery', charge === null ? DASH : `${charge}%`);
  set('w-ups-load', watts !== null ? `${watts} W` : load !== null ? `${load}%` : DASH);
  set('w-ups-runtime', minutes === null ? DASH : `${Math.round(minutes)} min`);
  const bar = el('w-ups-bar');
  if (bar) {
    bar.style.width = `${charge === null ? 0 : Math.min(100, Math.max(0, charge))}%`;
    bar.style.background = charge === null || charge >= 50 ? 'var(--ok2)' : charge < 20 ? 'var(--crit)' : 'var(--warn)';
  }
  return state;
}
