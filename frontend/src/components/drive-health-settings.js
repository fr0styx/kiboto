/**
 * Drive Health's own Settings, for the whole household (administrators): what used to sit at the
 * foot of every drive's page and under Settings > Notifications, in one place.
 *
 * - Never wake a sleeping drive to check: always on, shown locked; how often awake drives are read
 *   is said, not chosen (the fans follow those readings).
 * - Automatic checks: the self-test schedule, "Skip drives that are asleep" locked on.
 * - How strict Drive Health is (Home or Careful), copy to a checked spare by itself.
 * - Alerts (once, again only on a change; "I know about this" quiets one), the monthly report and
 *   the hard drive warning level: the notification settings (`notify_on_smart`, `drive_digest`,
 *   `hdd_temp_threshold`), saved through the same route as Settings > Notifications.
 * - When drives sleep stays in Settings > Power (a link).
 *
 * Each part shows only for the rights the server checks for it; a server without a setting leaves
 * its part out. Nothing here reads a drive.
 *
 * Laid out as its board (DriveSettings): a back button and the title, then the household's settings
 * as cards that flow in columns, the links out (drive sleep, bay layout) in an Advanced card last.
 */
import { api } from '../api.js';
import { html, raw } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { DIGEST_URL, openNotifications } from './drive-health-digest.js';
import { mountStrictness } from './drive-health-strict.js';
import { mountAutoSetting } from './drive-health-spare.js';
import { mountScheduleEditor } from './drive-health-schedule.js';
import { scheduleText } from './drive-health-tests.js';

/** "about every minute", "every 30 min": how often a drive is read, from seconds. */
export function everyWords(sec) {
  const s = Number(sec) || 0;
  if (s <= 0) return '';
  if (s < 90) return t('dhh.st_every_min', 'about every minute');
  return t('dhh.st_every_n', 'every {n} min', { n: Math.round(s / 60) });
}

/** The line about how often awake drives are read, from GET /api/drives/health's `intervals`. */
export function readingWords(iv) {
  if (!iv) return '';
  const awake = everyWords(Math.min(iv.hdd || Infinity, iv.nvme || Infinity));
  const idle = everyWords(iv.idle);
  if (!awake) return '';
  const first = t('dhh.st_awake', 'Awake drives are read {every}.', { every: awake });
  return idle
    ? `${first} ${t('dhh.st_idle', 'A hard drive with nothing to do is read {every}, so it can fall asleep.', { every: idle })}`
    : first;
}

const locked = (label, hint) =>
  html`<label class="dh-set-lock">
      <input type="checkbox" checked disabled />
      <span><strong>${label}</strong> <span class="dh-set-locked">${t('dhh.st_always', 'Always on')}</span></span>
    </label>
    <p class="dh-hint">${hint}</p>`;

const section = (id, title, body) =>
  html`<section class="dh-section dh-set dh-box" id="${id}">
    <h4>${title}</h4>
    ${body}
  </section>`;

const BACK = raw(
  '<svg class="dh-hbtn-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M15 18l-6-6 6-6"/></svg>'
);

/** The temperature limits per kind of drive: the hard drive warning level can be changed. */
export function limitsHtml(limits, warn, canChange) {
  const hdd = (limits && limits.hdd) || [];
  const nvme = (limits && limits.nvme) || [];
  const deg = (v) => (v != null ? `${v} °C` : '');
  const input = canChange
    ? html`<input type="number" id="dh-set-hdd-warn" min="30" max="80" value="${warn ?? hdd[0] ?? 50}" aria-label="${t('dhh.st_hdd_warn', 'Hard drives and SATA SSDs: warn at (°C)')}" data-i18n-aria-label="dhh.st_hdd_warn" /> °C`
    : deg(hdd[0]);
  return html`<table class="dh-readings dh-set-limits">
      <thead>
        <tr>
          <th scope="col">${t('dhh.st_kind', 'Kind of drive')}</th>
          <th scope="col">${t('dhh.st_warn', 'Warn at')}</th>
          <th scope="col">${t('dhh.st_hot', 'Too hot at')}</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <th scope="row">${t('dhh.st_hdd', 'Hard drives and SATA SSDs')}</th>
          <td>${input}</td>
          <td>${deg(hdd[1])}</td>
        </tr>
        <tr>
          <th scope="row">${t('dhh.nvme', 'NVMe drive')}</th>
          <td>${deg(nvme[0])}</td>
          <td>${deg(nvme[1])}</td>
        </tr>
      </tbody>
    </table>
    <p class="dh-hint">
      ${t('dhh.st_limits_hint', 'A drive given its own limit in “About this drive” uses its own. The fans follow the warmest drive.')}
    </p>`;
}

/**
 * The page. `ctx`: {intervals, limits, schedule, canAdmin (storage:admin), canConfig (system:config)}.
 * The parts read from the server (strictness, spare, notification settings) are filled by
 * mountSettings.
 */
export function settingsHtml(ctx) {
  const reading = readingWords(ctx.intervals);
  return html`<div class="dh-dhead">
      <button type="button" class="dh-back dh-hbtn dh-ibtn" data-dh-back aria-label="${t('dhp.back', 'All drives')}" data-i18n-aria-label="dhp.back">${BACK}</button>
      <div class="dh-dhead-text">
        <h3 class="dh-title dh-ptitle" id="dh-detail-title" tabindex="-1">${t('dhh.settings', 'Settings')}</h3>
        <p class="dh-sub">${t('dhh.st_intro', 'For every drive in this machine.')}</p>
      </div>
    </div>
    <div class="dh-set-grid">
    ${section(
      'dh-set-read',
      t('dhh.st_read', 'Reading the drives'),
      html`${locked(
        t('dhh.st_never_wake', 'Never wake a sleeping drive to check'),
        t(
          'dhh.st_never_wake_hint',
          'A sleeping drive keeps its last reading until it wakes by itself. Only “Read now” or a check on a drive’s page wakes one, after you confirm.'
        )
      )}
      ${reading ? html`<p>${reading}</p>` : ''}`
    )}
    ${
      ctx.canAdmin
        ? section(
            'dh-set-checks',
            t('dhh.auto', 'Automatic checks'),
            html`<p id="dh-set-sched-line">${ctx.schedule ? scheduleText(ctx.schedule) : ''}</p>
              <div id="dh-set-sched"></div>
              ${locked(
                t('dhh.st_skip', 'Skip drives that are asleep'),
                t('dhh.auto_skip', 'A drive that is asleep then is skipped, never woken.')
              )}`
          )
        : ''
    }
    ${ctx.canAdmin ? html`<div class="dh-section dh-set dh-box" id="dh-set-strict" hidden></div>` : ''}
    <div class="dh-section dh-set dh-box" id="dh-set-spare" hidden></div>
    ${
      ctx.canConfig
        ? html`${section(
            'dh-set-alerts',
            t('dhh.st_alerts', 'Alerts'),
            html`<label class="dh-set-switch"><input type="checkbox" data-dh-set="notify_on_smart" disabled />
                ${t('dhh.st_alert_label', 'Tell me when a drive needs a look')}</label>
              <p class="dh-hint">
                ${t('dhh.changes_hint', 'Alerts are sent once, and again only when something changes.')}
                ${t('dhh.st_ack_hint', '“I know about this” on a drive’s finding quiets it until it changes.')}
              </p>
              <button type="button" class="dh-link" data-dh-set-notif>
                ${t('dhh.st_where', 'Where alerts go: Notifications')}
              </button>`
          )}
          ${section(
            'dh-set-report',
            t('dhh.st_report', 'Monthly drive report'),
            html`<label class="dh-set-switch"><input type="checkbox" data-dh-set="drive_digest" disabled />
              ${t('alerts.drive_digest', 'Send a drive report on the 1st of each month')}</label>`
          )}`
        : ''
    }
    ${section('dh-set-temps', t('dhh.st_temps', 'Temperature limits'), limitsHtml(ctx.limits, null, false))}
    ${section(
      'dh-set-sleep',
      t('people.advanced', 'Advanced'),
      html`<ul class="dh-set-links">
        <li>
          <button type="button" class="dh-set-link" data-dh-set-power title="${t('dhh.st_sleep_text', 'When hard drives go to sleep is set with the rest of the power settings.')}" data-i18n-title="dhh.st_sleep_text">
            <span>${t('dhh.st_sleep', 'Drive sleep')}</span><span class="dh-hint">${t('dhh.st_sleep_open', 'Open Power settings')} ›</span>
          </button>
        </li>
        <li>
          <button type="button" class="dh-set-link" data-dh-open="bays">
            <span>${t('dhp.bays_title', 'Where they sit')}</span><span class="dh-hint">${t('mgmt.sidebar_storage', 'Storage')} ›</span>
          </button>
        </li>
        <li class="dh-set-link">
          <span>${t('dhh.st_kept', 'Readings kept')}</span><span class="dh-hint">${t('dhp.range_days', '{n, plural, one {# day} other {# days}}', { n: 90 })}</span>
        </li>
      </ul>`
    )}
    </div>`;
}

/** Saves one notification setting: the whole settings as read, with the one change (the route
 *  takes the full settings; masked secrets are kept by the server). */
async function saveNotify(change) {
  const cfg = await api.get(DIGEST_URL);
  const res = await api.post(DIGEST_URL, { ...cfg, ...change });
  return (res && res.config) || { ...cfg, ...change };
}

/** Fills the notification switches and the warning level; `onLimits()` after the level changed. */
async function mountNotify(pane, ctx, onLimits) {
  const cfg = await api.get(DIGEST_URL).catch(() => null);
  if (!cfg) {
    pane.querySelectorAll('#dh-set-alerts, #dh-set-report').forEach((el) => el.setAttribute('hidden', ''));
    return;
  }
  pane.querySelectorAll('[data-dh-set]').forEach((el) => {
    const box = /** @type {HTMLInputElement} */ (el);
    const key = box.dataset.dhSet || '';
    if (typeof cfg[key] !== 'boolean') return void box.closest('label')?.setAttribute('hidden', '');
    box.checked = cfg[key];
    box.disabled = false;
    box.addEventListener('change', async () => {
      const want = box.checked;
      try {
        const saved = await saveNotify({ [key]: want });
        box.checked = Boolean(saved[key]);
        showToast(t('notif.saved_short', 'Saved.'), 'success');
      } catch (e) {
        box.checked = !want;
        showToast(t('dh.ack_failed', 'Could not change that: {error}', { error: e?.message || '' }), 'error');
      }
    });
  });
  const temps = pane.querySelector('#dh-set-temps');
  if (!temps) return;
  temps.innerHTML = String(
    html`<h4>${t('dhh.st_temps', 'Temperature limits')}</h4>
      ${limitsHtml(ctx.limits, cfg.hdd_temp_threshold, true)}`
  );
  const input = /** @type {HTMLInputElement | null} */ (temps.querySelector('#dh-set-hdd-warn'));
  input?.addEventListener('change', async () => {
    const v = parseInt(input.value, 10);
    if (Number.isNaN(v)) return;
    const level = Math.max(30, Math.min(80, v));
    input.value = String(level);
    try {
      await saveNotify({ hdd_temp_threshold: level });
      showToast(t('notif.saved_short', 'Saved.'), 'success');
      onLimits?.();
    } catch (e) {
      showToast(t('dh.ack_failed', 'Could not change that: {error}', { error: e?.message || '' }), 'error');
    }
  });
}

/**
 * Draws the page into `pane` and fills its parts. `ctx` as settingsHtml, plus `rejudge()` after
 * the strictness changed and `onLimits()` after the warning level changed. Returns when all parts
 * were read.
 */
export async function mountSettings(pane, ctx) {
  if (!pane) return;
  pane.innerHTML = String(settingsHtml(ctx));
  pane.querySelector('[data-dh-set-notif]')?.addEventListener('click', openNotifications);
  pane
    .querySelector('[data-dh-set-power]')
    ?.addEventListener('click', () => /** @type {any} */ (window).openManagementSection?.('mgmt-sec-ups'));
  const sched = pane.querySelector('#dh-set-sched');
  if (sched && ctx.schedule) {
    mountScheduleEditor(sched, ctx.schedule, (saved) => {
      const line = pane.querySelector('#dh-set-sched-line');
      if (line && saved) line.textContent = scheduleText(saved);
      ctx.onSchedule?.(saved);
    });
    sched.querySelector('details')?.setAttribute('open', ''); // here the form is the point
  }
  const spare = /** @type {HTMLElement | null} */ (pane.querySelector('#dh-set-spare'));
  await Promise.all([
    ctx.canAdmin ? mountStrictness(pane.querySelector('#dh-set-strict'), () => ctx.rejudge?.()) : null,
    mountAutoSetting(spare).then(() => {
      if (spare && !spare.hidden)
        spare.insertAdjacentHTML('afterbegin', String(html`<h4>${t('dhh.st_spare', 'Copy to a spare')}</h4>`));
    }),
    ctx.canConfig ? mountNotify(pane, ctx, ctx.onLimits) : null,
  ]);
}
