/**
 * Switch off at night (audit A10) on the Power page: off by default. The NAS sets its wake-up clock
 * before it switches off, and never switches off without one.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';
import { cardTrouble, lookOnly } from './management/card-state.js';

const DAY_KEYS = [
  ['ps.d_mon', 'Mon'],
  ['ps.d_tue', 'Tue'],
  ['ps.d_wed', 'Wed'],
  ['ps.d_thu', 'Thu'],
  ['ps.d_fri', 'Fri'],
  ['ps.d_sat', 'Sat'],
  ['ps.d_sun', 'Sun'],
];

/** The status line under the title. */
export function scheduleStatus(st) {
  if (!st || !st.enabled) return t('ps.st_off', 'Off');
  const base = t('ps.st_on', 'Switches off at {off} and wakes at {wake}.', { off: st.off_at, wake: st.wake_at });
  if (st.last_note === 'no_wake')
    return `${base} ${t('ps.note_no_wake', 'Last time it stayed on: the wake-up clock could not be set.')}`;
  if (st.last_note === 'failed') return `${base} ${t('ps.note_failed', 'Last time switching off did not work.')}`;
  if (String(st.last_note || '').startsWith('postponed'))
    return `${base} ${t('ps.note_postponed', 'Tonight it waits: something is still running.')}`;
  return base;
}

function html(st) {
  const days = DAY_KEYS.map(
    ([k, en], i) =>
      `<label class="ps-day"><input type="checkbox" class="ps-day-input" data-ps-day="${i}"${st.days.includes(i) ? ' checked' : ''}><span>${escapeHtml(t(k, en))}</span></label>`
  ).join('');
  return `
    <div class="fw-head">
      <div>
        <h3 class="account-h" id="ps-title">${escapeHtml(t('ps.title', 'Switch off at night'))}</h3>
        <p class="fw-status" id="ps-status" aria-live="polite">${escapeHtml(scheduleStatus(st))}</p>
      </div>
      <input type="checkbox" class="sth-switch" role="switch" id="ps-toggle" aria-labelledby="ps-title"${st.enabled ? ' checked' : ''}${st.wake_possible ? '' : ' disabled'}>
    </div>
    <p class="fw-why">${escapeHtml(
      st.wake_possible
        ? t(
            'ps.help',
            'Saves power while nobody uses this Kiboto. It sets its wake-up clock first and never switches off without one; if a backup or a virtual machine is still running it waits up to two hours. Try it for one night first and check it came back in the morning.'
          )
        : t('ps.no_wake', "This Kiboto's wake-up clock can't be set from here, so it would not come back on by itself.")
    )}</p>
    <div class="ps-times">
      <label class="ddns-field"><span>${escapeHtml(t('ps.off_at', 'Switch off at'))}</span><input type="time" id="ps-off" value="${escapeHtml(st.off_at)}"></label>
      <label class="ddns-field"><span>${escapeHtml(t('ps.wake_at', 'Wake up at'))}</span><input type="time" id="ps-wake" value="${escapeHtml(st.wake_at)}"></label>
    </div>
    <div class="ps-nights-group" role="group" aria-labelledby="ps-nights-label">
      <div class="ps-nights-label" id="ps-nights-label">${escapeHtml(t('ps.nights', 'Nights'))}</div>
      <div class="ps-days">${days}</div>
    </div>
    <div class="ddns-actions"><button type="button" class="btn-pill-toggle is-primary" id="ps-save">${escapeHtml(t('ddns.save', 'Save'))}</button></div>
    <div class="fw-error" id="ps-error" role="alert" hidden></div>`;
}

export async function renderPowerScheduleCard(mount = document.getElementById('power-schedule-card')) {
  if (!mount) return null;
  let st;
  try {
    st = await api.get('/api/system/power-schedule');
  } catch (err) {
    cardTrouble(mount, err, () => renderPowerScheduleCard(mount));
    return null;
  }
  mount.classList.add('sth-card');
  mount.innerHTML = html(st);
  mount.hidden = false;
  if (lookOnly(mount, 'system:power')) return st; // its read is system:view, its save system:power
  const err = /** @type {HTMLElement} */ (mount.querySelector('#ps-error'));
  const send = async (enabled) => {
    err.hidden = true;
    const days = [...mount.querySelectorAll('[data-ps-day]')]
      .filter((b) => /** @type {HTMLInputElement} */ (b).checked)
      .map((b) => Number(/** @type {HTMLInputElement} */ (b).dataset.psDay));
    try {
      await api.put('/api/system/power-schedule', {
        enabled,
        off_at: /** @type {HTMLInputElement} */ (mount.querySelector('#ps-off')).value,
        wake_at: /** @type {HTMLInputElement} */ (mount.querySelector('#ps-wake')).value,
        days,
      });
      await renderPowerScheduleCard(mount);
    } catch (e) {
      const sw = /** @type {HTMLInputElement | null} */ (mount.querySelector('#ps-toggle'));
      if (sw) sw.checked = Boolean(st.enabled);
      err.textContent = e instanceof Error ? e.message : String(e);
      err.hidden = false;
    }
  };
  mount
    .querySelector('#ps-toggle')
    ?.addEventListener('change', (e) => send(/** @type {HTMLInputElement} */ (e.currentTarget).checked));
  mount.querySelector('#ps-save')?.addEventListener('click', () => send(st.enabled));
  return st;
}
