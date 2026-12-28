/**
 * System › Date and time → the NAS's time zone (setui-b): schedules, logs, alerts and the front
 * screen's clock follow it. It was a box under each person's own clock (Language and time), so one
 * administrator's choice of their own clock could move the server's; each is now set once, in its
 * place. GET/PUT /api/system/identity (system:config), and the front screen's layout keeps the zone.
 */
import { api } from '../../api.js';
import { currentLocale } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { state } from '../../state.js';
import { showToast } from '../../toast.js';
import { cityOf, zoneCatalog } from '../../time-zones.js';

const MOUNT = 'server-zone-mount';
/** The names a machine may have for UTC: one entry in the list, not two that read the same. */
const UTC_NAMES = /^(?:Etc\/)?(?:UTC|UCT|Universal|Zulu)$/;

/** Whether this browser can tell the time there: a machine may keep a rule of its own ("CET-1CEST"). */
export function zoneKnown(zone) {
  try {
    return Boolean(zone && new Intl.DateTimeFormat('en', { timeZone: zone }));
  } catch {
    return false;
  }
}

/** "Berlin, Central European Time"; the city alone where the browser has no name for the zone. */
function zoneWords(z) {
  if (z.id === 'UTC') return 'UTC';
  return z.country ? `${z.name}, ${z.country}` : z.name;
}

/** The control: one select of every zone by its city, the NAS's own chosen. */
export function zoneHtml(zone) {
  const all = zoneCatalog();
  const current = UTC_NAMES.test(zone) ? 'UTC' : zone;
  const known = all.some((z) => z.id === current);
  // a zone the browser does not know is named as the machine writes it
  const own = { id: current, name: zoneKnown(current) ? cityOf(current) : current, country: '' };
  const list = [...(known ? [] : [own]), ...all].sort(
    (a, b) => Number(b.id === 'UTC') - Number(a.id === 'UTC') || a.name.localeCompare(b.name, currentLocale())
  );
  return html`<div class="dt-row">
      <label class="dt-text" for="server-zone-select">
        <span class="dt-name">${t('setb.zone_short', 'Time zone')}</span>
        <span class="sth-muted">${t('setb.zone_follow', 'Schedules, logs, alerts and the front screen’s clock follow it.')}</span>
      </label>
      <select id="server-zone-select" class="tz-select-input dt-select">
        ${list.map((z) => html`<option value="${z.id}" ${z.id === current ? 'selected' : ''}>${zoneWords(z)}</option>`)}
      </select>
    </div>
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

/**
 * Draws the control; false when there is no place for it or the zone cannot be read.
 * @param {Document} [doc]
 * @param {(zone: string) => void} [told] hears the zone now, and each one saved
 */
export async function renderServerZone(doc = document, told = () => {}) {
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
      told(saved);
      showToast(t('setb.zone_saved', 'This Kiboto’s time zone is now {zone}', { zone: saved }), 'success');
    } catch (e) {
      select.value = saved;
      err.textContent = t('tz.server_failed', "The server's time zone wasn't changed: {error}", {
        error: /** @type {any} */ (e)?.message || '',
      });
      err.hidden = false;
    }
  });
  told(saved);
  return true;
}
