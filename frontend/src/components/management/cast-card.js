/**
 * Network → "Find TVs and speakers on the home network": an administrator's switch for casting
 * (off by default; turning it on is confirmed, since it opens local network discovery). While it
 * is on, the video player's Cast button lists Chromecast and Google TV, DLNA TVs and AirPlay
 * receivers; "Look now" shows here what answers.
 *
 * Newer Apple TVs ask to be paired once (AirPlay 2): "Pair" beside one asks the TV to show four
 * digits, typed here (POST /api/cast/pairing, then /api/cast/pairing/{id} with the PIN). Paired TVs
 * are listed with "Forget this device", which removes the pairing Kiboto keeps.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { cardTrouble } from './card-state.js';

const MOUNT = 'cast-card';
const KINDS = { chromecast: 'Chromecast', dlna: 'DLNA', airplay: 'AirPlay' };

/** The status line under the title. */
export function castStatus(st) {
  if (!st || !st.enabled) return t('cast.set_off', 'Off: Kiboto does not look for TVs and speakers.');
  return st.how === 'helper'
    ? t('cast.set_on_helper', 'On: a small helper on the host’s network looks when someone opens Cast.')
    : t('cast.set_on', 'On: Kiboto looks on the home network when someone opens Cast.');
}

/** What can be done with a found device here: pair it, or say it is paired. */
function pairPart(d) {
  if (d.paired) return html`<span class="nsv-xs-muted">${t('cast.paired_badge', 'Paired')}</span>`;
  if (!d.pairable) return '';
  return html`<button type="button" class="btn-pill-toggle is-small" data-cast-pair="${d.id}" aria-label="${t('cast.pair_with', 'Pair {name}', { name: d.name })}">${t('cast.pair', 'Pair')}</button>`;
}

/** The list of devices found, for the card. */
export function foundHtml(devices) {
  if (!devices.length) return html`<p class="nsv-xs-muted-2">${t('cast.none', 'No TVs or speakers found')}</p>`;
  const pairing = devices.some((d) => d.pairable && !d.paired);
  return html`<ul class="cast-found">
      ${devices.map(
        (d) => html`<li><span class="nsv-fs13-bold-strong">${d.name}</span>
        <span class="nsv-xs-muted">${[KINDS[d.kind] || d.kind, d.model].filter(Boolean).join(' · ')}</span>${pairPart(d)}</li>`
      )}
    </ul>
    ${pairing ? html`<p class="nsv-xs-muted-2">${t('cast.pair_help', 'Newer Apple TVs ask to be paired once. Kiboto asks the TV, the TV shows four digits, and you type them here.')}</p>` : ''}`;
}

/** The step where the PIN the TV shows is typed. */
export function pinHtml(name) {
  return html`<form class="cast-pair" data-cast-pin-form>
    <label class="nsv-xs-muted" for="cast-pin">${t('cast.pair_type_pin', 'Type the four digits {name} shows.', { name })}</label>
    <input id="cast-pin" class="cast-pin" type="text" inputmode="numeric" pattern="[0-9]{4}" maxlength="4" autocomplete="one-time-code" required>
    <button type="submit" class="btn-pill-toggle is-small">${t('cast.pair', 'Pair')}</button>
    <button type="button" class="btn-pill-toggle is-small" data-cast-pair-cancel>${t('cast.pair_cancel', 'Cancel')}</button>
  </form>`;
}

/** The Apple TVs paired with Kiboto, each with "Forget this device". */
export function pairedHtml(paired) {
  if (!paired.length) return '';
  return html`<div class="nsv-fs13-bold-strong">${t('cast.paired_title', 'Paired Apple TVs')}</div>
    <ul class="cast-found">
      ${paired.map(
        (p) => html`<li><span class="nsv-fs13-bold-strong">${p.name}</span>
          <button type="button" class="btn-pill-toggle is-small" data-cast-forget="${p.id}" data-name="${p.name}">${t('cast.forget', 'Forget this device')}</button></li>`
      )}
    </ul>`;
}

function cardHtml(st) {
  const on = Boolean(st && st.enabled);
  return html`<div class="nsv-row-3">
      <div class="nsv-row-4">
        <svg class="ic nsv-ic" aria-hidden="true"><use href="#i-net"/></svg>
        <div>
          <div class="nsv-fs13-bold-strong" id="cast-title">${t('cast.set_title', 'Find TVs and speakers on the home network')}</div>
          <div class="nsv-xs-muted" id="cast-status" aria-live="polite">${castStatus(st)}</div>
        </div>
      </div>
      <button type="button" class="btn-pill-toggle${on ? ' active' : ''}" id="cast-toggle" aria-pressed="${on ? 'true' : 'false'}" aria-labelledby="cast-title cast-toggle">${on ? t('cast.on', 'On') : t('cast.off', 'Off')}</button>
    </div>
    <div class="nsv-xs-muted-2">${t(
      'cast.set_help',
      'Lets people send a film from the video player to a Chromecast, Google TV, DLNA TV or AirPlay receiver at home. Kiboto asks the home network only, and the TV fetches the film from this NAS over the home network.'
    )}</div>
    ${on ? html`<div class="nsv-row-4"><button type="button" class="btn-pill-toggle is-small" id="cast-look">${t('cast.look_now', 'Look now')}</button></div>` : ''}
    <div id="cast-found" aria-live="polite"></div>
    <div id="cast-pair-step"></div>
    <div class="nsv-xs-muted" id="cast-pair-said" role="status"></div>
    <div id="cast-paired"></div>`;
}

const P = { devices: /** @type {any[]} */ ([]), pairing: /** @type {any} */ (null) };

function sayPair(card, text) {
  const out = card.querySelector('#cast-pair-said');
  if (out) out.textContent = text;
}

async function showPaired(card) {
  const box = card.querySelector('#cast-paired');
  if (!box) return;
  try {
    const r = await api.get('/api/cast/paired', { dedupe: false });
    box.innerHTML = pairedHtml(r.paired || []);
  } catch {
    box.textContent = '';
  }
}

async function startPairing(card, id) {
  const dev = P.devices.find((d) => d.id === id);
  const step = card.querySelector('#cast-pair-step');
  if (!dev || !step) return;
  sayPair(card, t('cast.pair_starting', 'Asking {name} for a PIN…', { name: dev.name }));
  try {
    P.pairing = await api.post('/api/cast/pairing', { device: id });
    step.innerHTML = pinHtml(dev.name);
    sayPair(card, '');
    /** @type {HTMLInputElement|null} */ (step.querySelector('#cast-pin'))?.focus();
  } catch (e) {
    sayPair(card, /** @type {Error} */ (e).message || t('cast.pair_failed', 'Pairing did not work.'));
  }
}

async function sendPin(card) {
  const step = card.querySelector('#cast-pair-step');
  const input = /** @type {HTMLInputElement|null} */ (card.querySelector('#cast-pin'));
  if (!P.pairing || !step || !input) return;
  const pairing = P.pairing;
  P.pairing = null;
  step.innerHTML = '';
  try {
    const r = await api.post(`/api/cast/pairing/${encodeURIComponent(pairing.pairing)}`, { pin: input.value.trim() });
    sayPair(card, t('cast.pair_done', '{name} is paired.', { name: r.name }));
    await Promise.all([look(card), showPaired(card)]);
  } catch (e) {
    sayPair(card, /** @type {Error} */ (e).message || t('cast.pair_failed', 'Pairing did not work.'));
  }
}

async function cancelPairing(card) {
  const pairing = P.pairing;
  P.pairing = null;
  const step = card.querySelector('#cast-pair-step');
  if (step) step.innerHTML = '';
  sayPair(card, '');
  if (pairing) await api.delete(`/api/cast/pairing/${encodeURIComponent(pairing.pairing)}`).catch(() => {});
}

async function forgetDevice(card, id, name) {
  try {
    await api.delete(`/api/cast/paired/${encodeURIComponent(id)}`);
    sayPair(card, t('cast.forget_done', '{name} is forgotten. Pair it again to send films to it.', { name }));
  } catch (e) {
    sayPair(card, /** @type {Error} */ (e).message || t('cast.save_failed', 'Casting could not be changed.'));
  }
  await showPaired(card);
}

function onCardClick(card, e) {
  const el = /** @type {HTMLElement} */ (e.target).closest(
    '[data-cast-pair],[data-cast-pair-cancel],[data-cast-forget]'
  );
  if (!el) return;
  if (el.hasAttribute('data-cast-pair')) startPairing(card, el.getAttribute('data-cast-pair'));
  else if (el.hasAttribute('data-cast-pair-cancel')) cancelPairing(card);
  else forgetDevice(card, el.getAttribute('data-cast-forget'), el.getAttribute('data-name') || '');
}

async function look(card) {
  const box = card.querySelector('#cast-found');
  if (box) box.textContent = t('cast.looking', 'Looking for TVs and speakers…');
  try {
    const r = await api.get('/api/cast/devices?refresh=true', { dedupe: false });
    P.devices = r.devices || [];
    if (box) box.innerHTML = foundHtml(P.devices);
  } catch (e) {
    if (box) box.textContent = /** @type {Error} */ (e).message || '';
  }
}

function draw(card, st) {
  card.innerHTML = cardHtml(st);
  card.querySelector('#cast-toggle')?.addEventListener('click', async () => {
    try {
      draw(card, await api.put('/api/cast/settings', { enabled: !st.enabled }));
    } catch (e) {
      if (/** @type {any} */ (e)?.error !== 'cancelled')
        showToast(/** @type {Error} */ (e).message || t('cast.save_failed', 'Casting could not be changed.'), 'error');
    }
  });
  card.querySelector('#cast-look')?.addEventListener('click', () => look(card));
  if (st && st.enabled) showPaired(card);
}

/** Draws the card into Network's services (administrators; the mount is admin-only). */
export async function loadCastCard(doc = document) {
  const card = doc.getElementById(MOUNT);
  if (!card) return;
  try {
    const st = await api.get('/api/cast/settings');
    card.hidden = false;
    if (!card.dataset.castWired) {
      card.dataset.castWired = '1'; // the card is drawn again on each toggle; its listeners are added once
      card.addEventListener('click', (e) => onCardClick(card, e));
      card.addEventListener('submit', (e) => {
        e.preventDefault();
        sendPin(card);
      });
    }
    draw(card, st);
  } catch (err) {
    cardTrouble(card, err, () => loadCastCard(doc), t('cast.set_title', 'Find TVs and speakers on the home network'));
  }
}
