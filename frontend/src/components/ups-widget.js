/**
 * The desktop's UPS widget: what the UPS says, and only that. With no UPS it says so and leads to
 * where one is set up; it never says "online" or shows a battery nobody reported (ups-reading.js).
 */
import { t } from '../i18n.js';
import { html } from '../html.js';
import { canOpen, currentUser } from '../route-access.js';
import { upsReading } from '../ups-reading.js';

const DASH = '—';
const num = (v) => (v === null || v === undefined || v === '' || !Number.isFinite(Number(v)) ? null : Number(v));

const COLOR = {
  none: 'var(--muted)',
  unreachable: 'var(--warn)',
  unreadable: 'var(--warn)',
  battery: 'var(--warn)',
  mains: 'var(--ok2)',
};

function badgeWord(state) {
  if (state === 'none') return t('upx.no_ups_short', 'No UPS');
  if (state === 'unreadable' || state === 'unreachable') return t('upx.no_reading', 'No reading');
  return state === 'battery' ? t('wid.ups_on_batt', 'ON BATT') : t('wid.ups_online', 'ONLINE');
}

/** With nothing to read: one line for why, and the way to Power for whoever may open it. */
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
  const may = Boolean(user) && canOpen('power', user);
  const key = `${line}|${may ? act : ''}`;
  if (box.dataset.key === key) return; // the readings come every few seconds: a focused button stays
  box.dataset.key = key;
  box.innerHTML = String(
    html`<span class="ups-w-line">${line}</span>${
      may ? html`<button type="button" class="btn-pill-toggle is-small" data-ups-setup>${act}</button>` : ''
    }`
  );
  box
    .querySelector('[data-ups-setup]')
    ?.addEventListener('click', () => /** @type {any} */ (window).openManagementWindow?.('mgmt-sec-ups'));
}

/** Draws one reading (stats.ups) into the widget. */
export function drawUpsWidget(ups, doc = document) {
  const card = doc.getElementById('widget-ups-gauge');
  if (!card || !ups) return null;
  const el = (id) => doc.getElementById(id);
  const state = upsReading(ups);
  const empty = state !== 'battery' && state !== 'mains';
  card.dataset.ups = state;
  const badge = el('w-ups-badge');
  if (badge) {
    badge.textContent = badgeWord(state);
    badge.style.color = COLOR[state];
  }
  if (empty) drawEmpty(card, state);
  else card.querySelector('.ups-w-empty')?.remove();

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
