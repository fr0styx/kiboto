/**
 * Drive Health's own Settings, for the whole household (administrators): what used to sit at the
 * foot of every drive's page and under Settings > Notifications, in one place.
 *
 * - Never wake a sleeping drive to check: always on, shown locked; how often awake drives are read
 *   is said, not chosen (the fans follow those readings).
 * - Automatic checks: the self-test schedule, "Skip drives that are asleep" locked on.
 * - How strict Drive Health is (Home or Careful), copy to a checked spare by itself.
 * - Alerts (once, again only on a change; "I know about this" quiets one) and the monthly report
 *   (with an example to look at first): the notification settings (`notify_on_smart`,
 *   `drive_digest`), saved through the same route as Settings > Notifications.
 * - Temperature limits per kind of drive (hard drives, SSDs, NVMe), Warning and Too hot, kept on the
 *   server per kind (/api/drives/temp-limits) for the verdicts, the alerts and the fans; storage
 *   administrators change them.
 * - When drives sleep stays in Settings > Power (a link).
 *
 * Each part shows only for the rights the server checks for it; a server without a setting leaves
 * its part out. Nothing here reads a drive.
 *
 * Laid out as its board (DriveSettings): a back button, the title, For me / Household and Find a
 * setting; then For me (drivecv-b: the person's own unit for temperatures, Technical details open
 * by themselves, the charts' starting range; drive-health-prefs.js) and the household's settings as
 * cards that flow in columns, the links out (drive sleep, bay layout) in an Advanced card last.
 *
 * SSD limits (drivecv-d): the life left and the data written an SSD is warned at ("Keep an eye on
 * it"), for the whole machine (/api/drives/ssd-limits); storage administrators change them, every
 * drive is judged again after a change. The defaults are what Drive Health always did.
 *
 * Alerts: "All drive alerts" (notify_on_smart) over one switch per kind of drive alert the alert
 * code tells apart (a verdict gets worse, a check fails, a drive gets too hot, an SSD under 10 %
 * life left, a drive gone missing or a new one: notifications.DRIVE_ALERT_KINDS); a kind's switch
 * rests while "All drive alerts" is off.
 */
import '../styles/drive-tools-lazy.css';
import { api } from '../api.js';
import { html, raw } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { DIGEST_URL, openNotifications } from './drive-health-digest.js';
import { mountStrictness } from './drive-health-strict.js';
import { mountAutoSetting } from './drive-health-spare.js';
import { mountScheduleEditor } from './drive-health-schedule.js';
import { scheduleText } from './drive-health-tests.js';
import { fromUnit, inUnit, myDrivePrefs, saveMyDrives, unitMark } from './drive-health-prefs.js';
import { RANGES, rangeWord } from './drive-health-history.js';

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

const FIND = raw(
  '<svg class="dh-set-find-ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>'
);

const BACK = raw(
  '<svg class="dh-hbtn-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M15 18l-6-6 6-6"/></svg>'
);

/** The kinds of drive with their own temperature limits, and the highest "too hot" each may have
 *  (fan safety: the fans run flat out there; backend/drive_temp_limits.py). */
const TEMP_KINDS = /** @type {Array<[string, () => string, number]>} */ ([
  ['hdd', () => t('dh.cmp_hdds', 'Hard drives'), 65],
  ['ssd', () => t('dh.cmp_ssds', 'SSDs'), 80],
  ['nvme', () => t('dhh.st_t_nvme', 'NVMe'), 90],
]);
export const TEMPS_URL = '/api/drives/temp-limits';

/** The temperature limits per kind of drive, Warning and Too hot; choosers for those who may change them. */
export function limitsHtml(limits, canChange) {
  // in the person's unit; what is saved stays °C (the verdicts, alerts and fans read it so)
  const deg = (v) => (v != null ? `${Math.round(inUnit(v))} ${unitMark()}` : '');
  const shown = (v) => Math.round(inUnit(v));
  const cell = (kind, i, label, top) => {
    const pair = (limits && limits[kind]) || [];
    if (!canChange || pair[i] == null) return deg(pair[i]);
    const [lo, hi] = i === 0 ? [30, top - 1] : [31, top];
    return html`<input type="number" class="dh-set-temp" data-dh-temp="${kind}" data-dh-temp-i="${i}" min="${shown(lo)}" max="${shown(hi)}" value="${shown(pair[i])}" aria-label="${label}" /> ${unitMark()}`;
  };
  const warn = t('toast.warning', 'Warning');
  const hot = t('dhp.limit_hot', 'Too hot');
  return html`<table class="dh-readings dh-set-limits">
      <thead>
        <tr>
          <th scope="col"><span class="sr-only">${t('dhh.st_kind', 'Kind of drive')}</span></th>
          <th scope="col">${warn}</th>
          <th scope="col">${hot}</th>
        </tr>
      </thead>
      <tbody>
        ${TEMP_KINDS.filter(([kind]) => limits && limits[kind]).map(
          ([kind, name, top]) =>
            html`<tr>
              <th scope="row">${name()}</th>
              <td>${cell(kind, 0, `${name()}: ${warn}`, top)}</td>
              <td>${cell(kind, 1, `${name()}: ${hot}`, top)}</td>
            </tr>`
        )}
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
  return html`${headHtml()}
    ${forMeHtml(myDrivePrefs())}
    <h3 class="dh-set-part-h" id="dh-set-house">${t('actv.household', 'Household')} <small class="dh-hint">${t('dhh.st_intro', 'For every drive in this machine.')}</small></h3>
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
            html`<label class="dh-set-switch dh-set-all"><input type="checkbox" data-dh-set="notify_on_smart" disabled />
                ${t('dhh.st_all', 'All drive alerts')}</label>
              <div class="dh-set-kinds" id="dh-set-kinds">
                ${KINDS.map(
                  ([key, label]) =>
                    html`<label class="dh-set-switch"><input type="checkbox" data-dh-set="${key}" data-dh-kind disabled /> ${label()}</label>`
                )}
              </div>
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
              ${t('alerts.drive_digest', 'Send a drive report on the 1st of each month')}</label>
              <button type="button" class="dh-link" data-dh-set-example>${t('dhh.st_example', 'See an example')} ›</button>`
          )}`
        : ''
    }
    ${section('dh-set-temps', t('dhh.st_temps', 'Temperature limits'), limitsHtml(ctx.limits, Boolean(ctx.canAdmin)))}
    <div class="dh-section dh-set dh-box" id="dh-set-ssd" hidden></div>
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
          <span>${t('dhh.st_kept', 'Readings kept')}</span><span class="dh-hint">${t('dhh.st_kept_v', '90 days, then one a day for a year')}</span>
        </li>
      </ul>`
    )}
    </div>
    <p class="dh-hint dh-set-none" id="dh-set-none" hidden>${t('acv.find_none', 'No setting matches.')}</p>`;
}

export const SSD_URL = '/api/drives/ssd-limits';

/** The SSD limits card: life left (%) and data written (TB, empty: off); inputs for those who may change them. */
export function ssdLimitsHtml(cfg, canChange) {
  const life = cfg.life_warn_pct;
  const tb = cfg.written_tb_warn;
  const off = t('dhs.off', 'Off');
  return html`<h4>${t('dhh.st_ssd', 'SSD limits')}</h4>
    <table class="dh-readings dh-set-limits">
      <tbody>
        <tr>
          <th scope="row"><label for="dh-set-life">${t('dhh.st_ssd_life', 'Warn when life left is at')}</label></th>
          <td>${canChange ? html`<input type="number" id="dh-set-life" min="10" max="50" step="1" value="${life}" /> %` : `${life} %`}</td>
        </tr>
        <tr>
          <th scope="row"><label for="dh-set-tbw">${t('dhh.st_ssd_tbw', 'Warn when it has written')}</label></th>
          <td>${canChange ? html`<input type="number" id="dh-set-tbw" min="1" max="100000" step="1" value="${tb ?? ''}" placeholder="${off}" /> TB` : tb != null ? `${tb} TB` : off}</td>
        </tr>
      </tbody>
    </table>
    <p class="dh-hint">
      ${t('dhh.st_ssd_hint', 'An SSD past either one says “Keep an eye on it”. Usual: 20 %, and no written-data warning (leave it empty).')}
    </p>`;
}

/** Reads the SSD limits into their card and saves a change at once; `onSaved()` after it was kept. */
export async function mountSsdLimits(host, canChange, onSaved) {
  if (!host) return;
  const cfg = await api.get(SSD_URL).catch(() => null);
  if (!cfg || typeof cfg.life_warn_pct !== 'number') return;
  let current = cfg;
  host.hidden = false;
  host.innerHTML = String(ssdLimitsHtml(current, canChange));
  host.addEventListener('change', async (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (!['dh-set-life', 'dh-set-tbw'].includes(el.id)) return;
    const n = Math.round(Number(el.value));
    const next =
      el.id === 'dh-set-life'
        ? { ...current, life_warn_pct: Math.max(10, Math.min(50, Number.isFinite(n) ? n : current.life_warn_pct)) }
        : { ...current, written_tb_warn: el.value.trim() === '' ? null : Math.max(1, Math.min(100000, n || 1)) };
    try {
      const saved = await api.put(SSD_URL, {
        life_warn_pct: next.life_warn_pct,
        written_tb_warn: next.written_tb_warn,
      });
      current = saved && typeof saved.life_warn_pct === 'number' ? saved : next;
      showToast(t('dhk.saved', 'Saved. The drives are judged again.'), 'success');
      onSaved?.();
    } catch (err) {
      showToast(
        t('dh.ack_failed', 'Could not change that: {error}', { error: /** @type {Error} */ (err)?.message || '' }),
        'error'
      );
    }
    host.innerHTML = String(ssdLimitsHtml(current, canChange));
  });
}

export const EXAMPLE_URL = '/api/drives/report-example';

/** "See an example": the monthly drive report as it would read now, in a sheet. Nothing is sent. */
export async function openReportExample() {
  document.getElementById('dh-report-example')?.remove();
  const dlg = /** @type {HTMLDialogElement} */ (document.createElement('dialog'));
  dlg.id = 'dh-report-example';
  dlg.className = 'drive-guide dt-dialog';
  dlg.setAttribute('aria-labelledby', 'dh-rx-title');
  const draw = (title, body) => {
    dlg.innerHTML = String(
      html`<h2 class="drive-guide-title" id="dh-rx-title">${title}</h2>
        <p class="drive-guide-who">${t('dhh.st_example_sub', 'How the report would read now. Nothing is sent.')}</p>
        ${body}
        <div class="drive-guide-actions">
          <button type="button" class="btn-pill-toggle" data-dh-rx-close>${t('dg.close', 'Close')}</button>
        </div>`
    );
  };
  dlg.addEventListener('click', (e) => {
    if (/** @type {HTMLElement} */ (e.target).closest('[data-dh-rx-close]')) dlg.remove();
  });
  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    dlg.remove();
  });
  draw(t('dhh.st_report', 'Monthly drive report'), html`<p class="dh-hint">${t('dh.loading', 'Loading…')}</p>`);
  document.body.append(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  try {
    const r = await api.get(EXAMPLE_URL);
    draw(r.title, html`<pre class="dh-report-text">${r.message}</pre>`);
  } catch (e) {
    draw(
      t('dhh.st_report', 'Monthly drive report'),
      html`<p class="fw-error" role="alert">${/** @type {Error} */ (e)?.message || ''}</p>`
    );
  }
  /** @type {HTMLElement | null} */ (dlg.querySelector('[data-dh-rx-close]'))?.focus();
  return dlg;
}

/** The kinds of drive alert the alert code tells apart, each with its household switch. */
/** @type {Array<[string, () => string]>} */
const KINDS = [
  ['drive_alert_verdict', () => t('dhh.st_k_verdict', 'A drive’s verdict gets worse')],
  ['drive_alert_check', () => t('dhh.st_k_check', 'A check fails')],
  ['drive_alert_hot', () => t('dhh.st_k_hot', 'A drive gets too hot')],
  ['drive_alert_life', () => t('dhh.st_k_life', 'An SSD has less than 10 % life left')],
  ['drive_alert_list', () => t('dhh.st_k_list', 'A drive goes missing or a new one appears')],
];

/** The page's head: back, the title, For me / Household, and Find a setting. */
function headHtml() {
  return html`<div class="dh-dhead dh-set-head">
    <button type="button" class="dh-back dh-hbtn dh-ibtn" data-dh-back aria-label="${t('dhp.back', 'All drives')}" data-i18n-aria-label="dhp.back">${BACK}</button>
    <h3 class="dh-title dh-ptitle" id="dh-detail-title" tabindex="-1">${t('dhh.settings', 'Settings')}</h3>
    <span class="dh-set-parts" role="group">
      <button type="button" class="dh-seg-b" data-dh-part="me" aria-pressed="false">${t('actv.for_me', 'For me')}</button>
      <button type="button" class="dh-seg-b" data-dh-part="house" aria-pressed="true">${t('actv.household', 'Household')}</button>
    </span>
    <label class="dh-set-find">${FIND}<input type="search" id="dh-set-find" placeholder="${t('actv.find_setting', 'Find a setting')}" aria-label="${t('actv.find_setting', 'Find a setting')}" data-i18n-placeholder="actv.find_setting" data-i18n-aria-label="actv.find_setting" /></label>
  </div>`;
}

/** One choice of a For me row: a radio drawn as a segment. */
const seg = (name, value, on, label) =>
  html`<label class="dh-seg-o"><input type="radio" name="${name}" value="${value}"${on ? raw(' checked') : ''} /><span>${label}</span></label>`;

/** For me: the person's own settings, one strip across the top (saved with their account). */
export function forMeHtml(p) {
  return html`<section class="dh-set-me dh-box" id="dh-set-me" aria-labelledby="dh-set-me-h">
    <div class="dh-set-me-cell"><h4 id="dh-set-me-h">${t('actv.for_me', 'For me')}</h4><small class="dh-hint">${t('actv.for_me_sub', 'Only your account. Follows you to every device.')}</small></div>
    <fieldset class="dh-set-me-cell dh-set-row"><legend>${t('dhh.st_unit', 'Temperatures in')}</legend>
      <span class="dh-seg">${seg('dh-unit', 'c', p.unit !== 'f', '°C')}${seg('dh-unit', 'f', p.unit === 'f', '°F')}</span>
    </fieldset>
    <label class="dh-set-me-cell dh-set-switch" for="dh-set-tech">
      <span><strong>${t('dhh.st_tech', 'Open technical details')}</strong><small class="dh-hint">${t('dhh.technical_sub', 'Every reading with its raw value, the drive’s own test log')}</small></span>
      <input type="checkbox" id="dh-set-tech"${p.technical ? raw(' checked') : ''} />
    </label>
    <fieldset class="dh-set-me-cell dh-set-row"><legend>${t('dhh.st_range', 'Charts start at')}</legend>
      <span class="dh-seg">${RANGES.map((d) => seg('dh-range', String(d), Number(p.range) === d, rangeWord(d)))}</span>
    </fieldset>
  </section>`;
}

/** Find a setting: the cards (and For me) whose words hold what was typed stay, the rest step aside. */
export function findSetting(pane, words) {
  const q = String(words || '')
    .trim()
    .toLowerCase();
  let shown = 0;
  pane.querySelectorAll('#dh-set-me, .dh-set-grid > .dh-set').forEach((el) => {
    if (el.hasAttribute('hidden')) return;
    const hit = !q || (el.textContent || '').toLowerCase().includes(q);
    el.classList.toggle('is-miss', !hit);
    if (hit) shown += 1;
  });
  const none = /** @type {HTMLElement | null} */ (pane.querySelector('#dh-set-none'));
  if (none) none.hidden = shown > 0;
  const house = pane.querySelector('#dh-set-house');
  house?.classList.toggle(
    'is-miss',
    Boolean(q) && !pane.querySelector('.dh-set-grid > .dh-set:not([hidden]):not(.is-miss)')
  );
  return shown;
}

/** Saves one For me change; a refused save says so and draws the choice as it was. */
async function saveMine(pane, change) {
  try {
    await saveMyDrives(change);
    showToast(t('notif.saved_short', 'Saved.'), 'success');
    return true;
  } catch (e) {
    showToast(t('dh.ack_failed', 'Could not change that: {error}', { error: e?.message || '' }), 'error');
    const me = pane.querySelector('#dh-set-me');
    if (me) me.outerHTML = String(forMeHtml(myDrivePrefs()));
    return false;
  }
}

let _onUnit = /** @type {(() => void) | null} */ (null);

/** Wires For me, the part buttons and Find a setting; `onUnit()` after the unit changed. The pane
 *  outlives this page (a drive's page is drawn into it too): its listeners are added once. */
function wireHead(pane, onUnit) {
  _onUnit = onUnit;
  pane
    .querySelector('#dh-set-find')
    ?.addEventListener('input', (e) => findSetting(pane, /** @type {HTMLInputElement} */ (e.target).value));
  if (pane.dataset.dhSetWired) return;
  pane.dataset.dhSetWired = '1';
  pane.addEventListener('change', async (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (el.name === 'dh-unit' && (await saveMine(pane, { unit: el.value === 'f' ? 'f' : 'c' }))) _onUnit?.();
    if (el.name === 'dh-range') await saveMine(pane, { range: Number(el.value) });
    if (el.id === 'dh-set-tech') await saveMine(pane, { technical: el.checked });
  });
  pane.addEventListener('click', (e) => {
    const b = /** @type {HTMLElement} */ (e.target).closest('[data-dh-part]');
    if (!b) return;
    const part = /** @type {HTMLElement} */ (b).dataset.dhPart;
    pane.querySelectorAll('[data-dh-part]').forEach((x) => {
      x.setAttribute('aria-pressed', String(/** @type {HTMLElement} */ (x).dataset.dhPart === part));
    });
    pane.querySelector(part === 'house' ? '#dh-set-house' : '#dh-set-me')?.scrollIntoView?.({ block: 'start' });
  });
}

/** Saves one notification setting: the whole settings as read, with the one change (the route
 *  takes the full settings; masked secrets are kept by the server). */
async function saveNotify(change) {
  const cfg = await api.get(DIGEST_URL);
  const res = await api.post(DIGEST_URL, { ...cfg, ...change });
  return (res && res.config) || { ...cfg, ...change };
}

/** Fills the notification switches. */
async function mountNotify(pane) {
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
      restKinds(pane);
    });
  });
  restKinds(pane);
}

/** Each kind's switch rests (greyed, unchangeable) while "All drive alerts" is off. */
export function restKinds(pane) {
  const all = /** @type {HTMLInputElement | null} */ (pane.querySelector('[data-dh-set="notify_on_smart"]'));
  const off = Boolean(all) && !all?.checked;
  pane.querySelector('#dh-set-kinds')?.classList.toggle('is-resting', off);
  pane.querySelectorAll('[data-dh-kind]').forEach((el) => {
    const box = /** @type {HTMLInputElement} */ (el);
    if (!box.closest('label')?.hasAttribute('hidden') && all && !all.disabled) box.disabled = off;
  });
}

/** The temperature limits card, in the person's unit; a change is saved at once (both values of
 *  its kind: the other one as shown) and `onLimits()` follows. */
function drawTemps(pane, ctx) {
  const temps = pane.querySelector('#dh-set-temps');
  if (!temps) return;
  temps.innerHTML = String(
    html`<h4>${t('dhh.st_temps', 'Temperature limits')}</h4>
      ${limitsHtml(ctx.limits, Boolean(ctx.canAdmin))}`
  );
}

/** Saves one chooser of the temperature card; a refused value is drawn back as it was. */
async function saveTemp(pane, ctx, input) {
  const kind = input.dataset.dhTemp || '';
  const pair = [...((ctx.limits && ctx.limits[kind]) || [])];
  const v = parseFloat(input.value);
  if (!pair.length || Number.isNaN(v)) return void drawTemps(pane, ctx);
  const top = (TEMP_KINDS.find(([k]) => k === kind) || [])[2] || 90;
  const i = Number(input.dataset.dhTempI);
  const c = Math.round(fromUnit(v));
  // warning from 30 °C up to below "too hot"; "too hot" above the warning, at most the kind's top (fan safety)
  pair[i] = i === 0 ? Math.max(30, Math.min(pair[1] - 1, c)) : Math.max(pair[0] + 1, Math.min(top, c));
  try {
    const saved = await api.put(TEMPS_URL, { kind, warn: pair[0], hot: pair[1] });
    ctx.limits = (saved && saved.limits) || { ...ctx.limits, [kind]: pair };
    showToast(t('dhk.saved', 'Saved. The drives are judged again.'), 'success');
    ctx.onLimits?.();
  } catch (e) {
    showToast(t('dh.ack_failed', 'Could not change that: {error}', { error: e?.message || '' }), 'error');
  }
  drawTemps(pane, ctx);
}

/**
 * Draws the page into `pane` and fills its parts. `ctx` as settingsHtml, plus `rejudge()` after
 * the strictness changed and `onLimits()` after the warning level changed. Returns when all parts
 * were read.
 */
export async function mountSettings(pane, ctx) {
  if (!pane) return;
  pane.innerHTML = String(settingsHtml(ctx));
  wireHead(pane, () => {
    drawTemps(pane, ctx);
    ctx.onUnit?.();
  });
  pane.querySelector('#dh-set-temps')?.addEventListener('change', (e) => {
    const input = /** @type {HTMLInputElement} */ (e.target);
    if (input.dataset.dhTemp) saveTemp(pane, ctx, input);
  });
  pane.querySelector('[data-dh-set-notif]')?.addEventListener('click', openNotifications);
  pane.querySelector('[data-dh-set-example]')?.addEventListener('click', () => openReportExample());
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
    mountAutoSetting(spare, Boolean(ctx.canAdmin)).then(() => {
      if (spare && !spare.hidden)
        spare.insertAdjacentHTML('afterbegin', String(html`<h4>${t('dhh.st_spare', 'Copy to a spare')}</h4>`));
    }),
    ctx.canConfig ? mountNotify(pane) : null,
    mountSsdLimits(pane.querySelector('#dh-set-ssd'), Boolean(ctx.canAdmin), () => ctx.rejudge?.()),
  ]);
}
