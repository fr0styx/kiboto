/**
 * Let hard drives sleep (off by default), only where Kiboto is the machine's system: elsewhere the
 * host's own spin-down setting decides and the card stays hidden. On Settings › Storage (setcv-a):
 * a switch, how many drives sleep now (the live readings, no drive asked) and Sleep after.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { state } from '../state.js';
import { escapeHtml } from '../utils.js';
import { cardTrouble, lookOnly } from './management/card-state.js';

/** "20 minutes", "1 hour", "2 hours". */
export function duration(minutes) {
  if (minutes < 60) return t('hdsleep.n_min', '{n, plural, one {# minute} other {# minutes}}', { n: minutes });
  if (minutes === 60) return t('hdsleep.one_hour', '1 hour');
  return t('hdsleep.n_hours', '{n, plural, one {# hour} other {# hours}}', { n: minutes / 60 });
}

/** "Off", "After 20 minutes". */
export function sleepLabel(minutes) {
  return minutes ? t('hdsleep.after', 'After {time}', { time: duration(minutes) }) : t('hdsleep.off', 'Off');
}

/** The status line: the setting, then any drive that was asleep or refused. */
export function sleepStatus(st) {
  if (!st || !st.minutes) return t('hdsleep.st_off', 'Off: the drives keep spinning.');
  const rows = st.last || [];
  const base = t('hdsleep.st_on', 'Spinning drives sleep after {time} with nothing to do.', {
    time: duration(st.minutes),
  });
  const failed = rows.filter((r) => r.state === 'failed').map((r) => r.drive);
  const asleep = rows.filter((r) => r.state === 'asleep').map((r) => r.drive);
  const parts = [base];
  if (!rows.length) parts.push(t('hdsleep.none', 'No spinning data drives were found.'));
  if (failed.length)
    parts.push(t('hdsleep.failed', 'These drives refused the timer: {list}.', { list: failed.join(', ') }));
  if (asleep.length)
    parts.push(t('hdsleep.asleep', 'Asleep, so left alone until the next start: {list}.', { list: asleep.join(', ') }));
  return parts.join(' ');
}

/** "Asleep now: 4 of 6 drives": the live readings' spinning drives (not NVMe, not USB). */
export function asleepLine(stats = state.latestStats) {
  const disks = (Array.isArray(stats?.disks) ? stats.disks : []).filter((d) => !d.is_nvme && !d.usb && !d.virtual);
  if (!disks.length) return '';
  return t('setcv.asleep_of', 'Asleep now: {n} of {all} drives', {
    n: disks.filter((d) => d.standby).length,
    all: disks.length,
  });
}

// the time a switched-on sleep starts with: the one chosen before, else 30 minutes (the board's)
let _lastOn = 30;

function html(st) {
  const on = Boolean(st.minutes);
  const opts = st.choices
    .filter((m) => m > 0)
    .map(
      (m) =>
        `<option value="${m}"${m === (st.minutes || _lastOn) ? ' selected' : ''}>${escapeHtml(sleepLabel(m))}</option>`
    )
    .join('');
  const asleep = asleepLine();
  return `
    <div class="sth-card-head">
      <h4 class="sth-card-title" id="ds-title">${escapeHtml(t('hdsleep.title', 'Let hard drives sleep'))}</h4>
      <input type="checkbox" role="switch" class="sth-switch" id="ds-on" aria-labelledby="ds-title"${on ? ' checked' : ''}>
    </div>
    <p class="sth-muted">${escapeHtml(
      t(
        'hdsleep.help',
        'A spinning drive with nothing to do stops after this long and starts again the moment it is needed, which takes a few seconds. Saves power and noise; the system disk and USB drives are left out.'
      )
    )}</p>
    ${asleep ? `<p class="sth-note" id="ds-asleep">${escapeHtml(asleep)}</p>` : ''}
    <label class="sth-field" id="ds-after"${on ? '' : ' hidden'}><span>${escapeHtml(t('hdsleep.label', 'Sleep after'))}</span><select id="ds-minutes" class="tz-select-input">${opts}</select></label>
    <p class="sth-muted" id="ds-status" aria-live="polite">${escapeHtml(sleepStatus(st))}</p>
    <div class="fw-error" id="ds-error" role="alert" hidden></div>`;
}

export async function renderDriveSleepCard(mount = document.getElementById('drive-sleep-card')) {
  if (!mount) return null;
  let st;
  try {
    st = await api.get('/api/system/drive-sleep');
  } catch (err) {
    cardTrouble(mount, err, () => renderDriveSleepCard(mount));
    return null;
  }
  if (!st.applies) {
    mount.hidden = true;
    return st;
  }
  mount.innerHTML = html(st);
  mount.hidden = false;
  if (lookOnly(mount, 'system:power')) return st; // a storage admin opens Drive care, the save needs system:power
  const err = /** @type {HTMLElement} */ (mount.querySelector('#ds-error'));
  const pick = /** @type {HTMLSelectElement} */ (mount.querySelector('#ds-minutes'));
  const sw = /** @type {HTMLInputElement} */ (mount.querySelector('#ds-on'));
  const save = async (minutes) => {
    err.hidden = true;
    try {
      await api.put('/api/system/drive-sleep', { minutes });
      if (minutes) _lastOn = minutes;
      await renderDriveSleepCard(mount);
    } catch (e) {
      err.textContent = e instanceof Error ? e.message : String(e);
      err.hidden = false;
      sw.checked = Boolean(st.minutes);
    }
  };
  pick.addEventListener('change', () => save(Number(pick.value)));
  sw.addEventListener('change', () => save(sw.checked ? Number(pick.value) || _lastOn : 0));
  return st;
}
