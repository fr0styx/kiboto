// Changing the automatic SMART self-tests (B13): the schedule could only be read on the page. The
// server keeps skipping drives that sleep, whatever is chosen here.
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { hourLabel } from '../format.js';
import { showToast } from '../toast.js';
import { weekdayName } from './drive-health-tests.js';

const SHORT = ['disabled', 'daily', 'weekly', 'monthly'];
const LONG = ['disabled', 'monthly'];

function word(every) {
  return (
    {
      disabled: t('dhs.off', 'Off'),
      daily: t('dh.every_day', 'every day'),
      weekly: t('dh.every_week', 'every week'),
      monthly: t('dh.every_month', 'every month'),
    }[every] || every
  );
}

function select(name, options, value, label, extra = '') {
  return `<select data-dhs="${name}" aria-label="${escapeHtml(label)}"${extra}>${options
    .map(
      (o) =>
        `<option value="${escapeHtml(String(o.value))}"${String(o.value) === String(value) ? ' selected' : ''}>${escapeHtml(o.label)}</option>`
    )
    .join('')}</select>`;
}

const hours = () => Array.from({ length: 24 }, (_, h) => ({ value: h, label: hourLabel(h) }));
const days = () => Array.from({ length: 28 }, (_, d) => ({ value: d + 1, label: String(d + 1) }));
const weekdays = () => Array.from({ length: 7 }, (_, d) => ({ value: d, label: weekdayName(d) }));

/** The short test's day: a day of the month when monthly, a weekday when weekly, none when daily. */
function shortDaySelects(every, day) {
  const monthDay = every === 'monthly' ? day || 1 : 1;
  const weekDay = every === 'weekly' ? (day ?? 0) % 7 : 0;
  return `${select('short_test_day', days(), monthDay, t('dhp.short_day', 'On what day of the month'), ` data-dhs-when="monthly"${every === 'monthly' ? '' : ' hidden'}`)}
      ${select('short_test_day', weekdays(), weekDay, t('dhp.short_weekday', 'On what day of the week'), ` data-dhs-when="weekly"${every === 'weekly' ? '' : ' hidden'}`)}`;
}

/** The form, filled from the schedule as the server sends it. */
export function scheduleFormHtml(cfg) {
  const c = cfg || {};
  const shortEvery = c.short_test_interval || 'monthly';
  const longEvery = c.extended_test_interval || 'monthly';
  return `<details class="dhs-edit"><summary>${escapeHtml(t('dhs.change', 'Change'))}</summary>
    <div class="dhs-row"><span>${escapeHtml(t('dh.test_short', 'Short test'))}</span>
      ${select(
        'short_test_interval',
        SHORT.map((v) => ({ value: v, label: word(v) })),
        shortEvery,
        t('dhs.short_every', 'How often the short test runs')
      )}
      ${shortDaySelects(shortEvery, c.short_test_day)}
      ${select('short_test_hour', hours(), c.short_test_hour ?? 2, t('dhs.short_hour', 'At what hour'))}</div>
    <div class="dhs-row"><span>${escapeHtml(t('dh.test_long', 'Long test'))}</span>
      ${select(
        'extended_test_interval',
        LONG.map((v) => ({ value: v, label: word(v) })),
        longEvery,
        t('dhs.long_every', 'How often the long test runs')
      )}
      ${select('extended_test_day', days(), c.extended_test_day ?? 15, t('dhs.long_day', 'On what day of the month'))}
      ${select('extended_test_hour', hours(), c.extended_test_hour ?? 3, t('dhs.long_hour', 'At what hour'))}</div>
    <p class="dhs-note">${escapeHtml(t('dhs.note', 'A drive that is asleep at that time is never woken: its long test runs once it is awake.'))}</p>
    <button type="button" class="btn-pill-toggle" data-dhs-save>${escapeHtml(t('dhs.save', 'Save'))}</button>
  </details>`;
}

/** What the form says, as the server takes it. */
export function readScheduleForm(root) {
  const out = {};
  root.querySelectorAll('[data-dhs]').forEach((el) => {
    if (/** @type {HTMLElement} */ (el).hidden) return; // the day picker that does not apply
    const v = /** @type {HTMLSelectElement} */ (el).value;
    const key = /** @type {HTMLElement} */ (el).dataset.dhs || '';
    out[key] = /hour|day/.test(key) ? parseInt(v, 10) : v;
  });
  return out;
}

/** Puts the form in `host`; `onSaved(schedule)` gets what the server kept. */
export function mountScheduleEditor(host, cfg, onSaved) {
  if (!host || !cfg) return;
  host.innerHTML = scheduleFormHtml(cfg);
  const every = /** @type {HTMLSelectElement | null} */ (host.querySelector('[data-dhs="short_test_interval"]'));
  every?.addEventListener('change', () => {
    host.querySelectorAll('[data-dhs-when]').forEach((el) => {
      /** @type {HTMLElement} */ (el).hidden = /** @type {HTMLElement} */ (el).dataset.dhsWhen !== every.value;
    });
  });
  const btn = /** @type {HTMLButtonElement | null} */ (host.querySelector('[data-dhs-save]'));
  if (!btn) return;
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      const saved = await api.post('/api/storage/smart/schedule', readScheduleForm(host));
      showToast(t('dhs.saved', 'Saved.'), 'success');
      onSaved?.(saved);
    } catch (err) {
      showToast(/** @type {Error} */ (err)?.message || t('dhs.failed', "That didn't save."), 'error');
    } finally {
      btn.disabled = false;
    }
  };
}
