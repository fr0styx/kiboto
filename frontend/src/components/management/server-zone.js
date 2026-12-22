/**
 * System › Date and time → the NAS's time zone (setui-b): schedules, logs, alerts and the front
 * screen's clock follow it. It was a box under each person's own clock (Language and time), so one
 * administrator's choice of their own clock could move the server's; each is now set once, in its
 * place. GET/PUT /api/system/identity (system:config), and the front screen's layout keeps the zone.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { state } from '../../state.js';
import { showToast } from '../../toast.js';
import { allZones, cityOf } from '../../time-zones.js';

const MOUNT = 'server-zone-mount';

/** The control: one select of every zone, the NAS's own chosen. */
export function zoneHtml(current) {
  const zones = allZones();
  const list = current && !zones.includes(current) ? [current, ...zones] : zones;
  return html`<label class="kb-field" for="server-zone-select">
      <span class="kb-title">${t('setb.zone_title', 'Time zone of this Kiboto')}</span>
      <span class="kb-muted">${t('setb.zone_desc', 'Schedules, logs, alerts and the front screen’s clock follow it. Your own clock is under You.')}</span>
      <select id="server-zone-select" class="tz-select-input">
        ${list.map((z) => html`<option value="${z}" ${z === current ? 'selected' : ''}>${z === 'UTC' ? 'UTC' : `${cityOf(z)} (${z})`}</option>`)}
      </select>
    </label>
    <p class="ddns-error" data-zone-error role="alert" hidden></p>`;
}

/** Sets the NAS's zone and the front screen's clock with it. */
export async function setServerZone(zone) {
  await api.put('/api/system/identity', { timezone: zone });
  state.currentTimezone = zone;
  await import('../mini-preview.js')
    .then((m) => {
      m.applyDashboardLayout();
      return m.persistDashboardLayout();
    })
    .catch(() => {});
  return zone;
}

/** Draws the control; false when there is no place for it or the zone cannot be read. */
export async function renderServerZone(doc = document) {
  const mount = doc.getElementById(MOUNT);
  if (!mount) return false;
  const id = await api.get('/api/system/identity').catch(() => null);
  mount.hidden = !id;
  if (!id) return false;
  mount.innerHTML = String(zoneHtml(id.timezone || 'UTC'));
  const select = /** @type {HTMLSelectElement} */ (mount.querySelector('#server-zone-select'));
  const err = /** @type {HTMLElement} */ (mount.querySelector('[data-zone-error]'));
  let saved = select.value;
  select.addEventListener('change', async () => {
    err.hidden = true;
    try {
      saved = await setServerZone(select.value);
      showToast(t('setb.zone_saved', 'This Kiboto’s time zone is now {zone}', { zone: saved }), 'success');
    } catch (e) {
      select.value = saved;
      err.textContent = t('tz.server_failed', "The server's time zone wasn't changed: {error}", {
        error: /** @type {any} */ (e)?.message || '',
      });
      err.hidden = false;
    }
  });
  return true;
}
