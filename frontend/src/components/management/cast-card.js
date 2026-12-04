/**
 * Network → "Find TVs and speakers on the home network": an administrator's switch for casting
 * (off by default; turning it on is confirmed, since it opens local network discovery). While it
 * is on, the video player's Cast button lists Chromecast and Google TV, DLNA TVs and AirPlay
 * receivers; "Look now" shows here what answers.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';

const MOUNT = 'cast-card';
const KINDS = { chromecast: 'Chromecast', dlna: 'DLNA', airplay: 'AirPlay' };

/** The status line under the title. */
export function castStatus(st) {
  if (!st || !st.enabled) return t('cast.set_off', 'Off: Kiboto does not look for TVs and speakers.');
  return st.how === 'helper'
    ? t('cast.set_on_helper', 'On: a small helper on the host’s network looks when someone opens Cast.')
    : t('cast.set_on', 'On: Kiboto looks on the home network when someone opens Cast.');
}

/** The list of devices found, for the card. */
export function foundHtml(devices) {
  if (!devices.length) return html`<p class="nsv-xs-muted-2">${t('cast.none', 'No TVs or speakers found')}</p>`;
  return html`<ul class="cast-found">
    ${devices.map(
      (d) => html`<li><span class="nsv-fs13-bold-strong">${d.name}</span>
        <span class="nsv-xs-muted">${[KINDS[d.kind] || d.kind, d.model].filter(Boolean).join(' · ')}</span></li>`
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
    <div id="cast-found" aria-live="polite"></div>`;
}

async function look(card) {
  const box = card.querySelector('#cast-found');
  if (box) box.textContent = t('cast.looking', 'Looking for TVs and speakers…');
  try {
    const r = await api.get('/api/cast/devices?refresh=true', { dedupe: false });
    if (box) box.innerHTML = foundHtml(r.devices || []);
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
}

/** Draws the card into Network's services (administrators; the mount is admin-only). */
export async function loadCastCard(doc = document) {
  const card = doc.getElementById(MOUNT);
  if (!card) return;
  try {
    const st = await api.get('/api/cast/settings');
    card.hidden = false;
    draw(card, st);
  } catch {
    card.hidden = true; // not an administrator, or an older server
  }
}
