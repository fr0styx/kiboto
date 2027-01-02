/**
 * Protection jobs (B12a, REL-12): backups, snapshots and monthly scrubs in one list, each with
 * whether it is fine, failed, overdue, run by the host, or off. The monthly check's switch lives on
 * Settings › Storage (setcv-a: one place for each setting); Backup's list links there.
 */
import { api } from '../../api.js';
import { t } from '../../i18n.js';
import { html } from '../../html.js';
import { formatDateTime, formatTime } from '../../format.js';
import { showToast } from '../../toast.js';
import { absoluteDate, relativeDate } from '../fm-kinds.js';

const CARD_ID = 'protection-jobs-card';

const KIND = {
  backup: () => t('prot.kind_backup', 'Backup'),
  replication: () => t('jobs.kind_replication', 'Replication'),
  offsite: () => t('prot.kind_offsite', 'Off-site backup'),
  snapshot: () => t('prot.kind_snapshot', 'Snapshots'),
  scrub: () => t('prot.kind_scrub', 'Monthly check'),
};
const STATUS = {
  ok: () => t('prot.ok', 'Fine'),
  failed: () => t('prot.failed', 'Failed'),
  overdue: () => t('prot.overdue', 'Overdue'),
  host_owned: () => t('prot.host_owned', 'Run by the host'),
  unavailable: () => t('prot.unavailable', 'Not available'),
  off: () => t('prot.off', 'Off'),
};

const label = (map, key) => (map[key] || (() => key))();

function toggleHtml(j) {
  if (j.kind !== 'scrub' || !(j.status === 'off' || j.enabled)) return '';
  const name = t('prot.scrub_switch', 'Check {pool} for errors once a month', { pool: j.name });
  return html`<input type="checkbox" role="switch" class="sth-switch" data-scrub-pool="${j.id}" aria-label="${name}" ${j.enabled ? 'checked' : ''}>`;
}

/** The reason under a state, said once and in the page's language: the server's English reason for a
 *  monthly check that is off repeated the word ("Off off: a scrub spins up…", Backup B12). */
export function whyText(j) {
  if (j.kind === 'replication') {
    if (j.status === 'failed') return t('bk.i_failed', '{name}: the last backup failed.', { name: j.name });
    if (j.status === 'overdue')
      return t('overview.backup_overdue', 'Backup "{subject}" has not finished lately.', { subject: j.name });
    return '';
  }
  if (j.kind === 'scrub' && j.status === 'off') {
    return j.why && j.why !== 'off' ? t('prot.scrub_off_why', 'Turning it on wakes the disks once a month.') : '';
  }
  return j.why || '';
}

/** How a state looks: a green dot when fine, amber when it needs a look, grey when off or not Kiboto's. */
const TONE = { ok: 'ok', failed: 'warn', overdue: 'warn' };

/**
 * The list as rows (the SettingsBackupSafe board; it was a table with capital-letter headers): what it
 * is and its name, its state with a dot and why, when it last went well, and a switch where it has one.
 * `foot` is a last row, for a note and its button.
 */
export function jobsHtml(jobs, { switches = false, foot = '' } = {}) {
  if (!jobs.length)
    return html`<p class="kb-muted">${t('prot.none', 'Nothing protects your data yet. Set up a backup on Backup › Copies elsewhere.')}</p>`;
  return html`<ul class="prot-list">${jobs.map((j) => {
    const why = whyText(j);
    const sw = switches ? toggleHtml(j) : '';
    return html`<li class="prot-row prot-${j.status}">
      <span class="prot-what"><span class="prot-kind">${label(KIND, j.kind)}</span><span class="prot-name">${j.name}</span></span>
      <span class="prot-state" data-tone="${TONE[j.status] || 'idle'}"><span class="prot-status">${label(STATUS, j.status)}</span>${
        why ? html`<span class="prot-why"> · ${why}</span>` : ''
      }</span>
      <span class="prot-when" title="${j.last_ok ? `${t('prot.last_ok', 'Last success')}: ${absoluteDate(Number(j.last_ok))}` : t('prot.last_ok', 'Last success')}">${j.last_ok ? relativeDate(Number(j.last_ok)) : '—'}</span>${
        sw ? html`<span class="prot-switch">${sw}</span>` : ''
      }
    </li>`;
  })}${foot ? html`<li class="prot-row prot-foot">${foot}</li>` : ''}</ul>`;
}

/** Turns a pool's monthly check on or off from its switch, then draws the list again. */
function wireScrubSwitches(card, redraw) {
  card.querySelectorAll('[data-scrub-pool]').forEach((sw) => {
    sw.addEventListener('change', async () => {
      sw.disabled = true;
      try {
        // switching on for spinning disks asks to confirm first (428, handled by api.js)
        await api.put(`/api/protection/scrub/${encodeURIComponent(sw.dataset.scrubPool)}`, { enabled: sw.checked });
        await redraw();
      } catch (err) {
        sw.checked = !sw.checked;
        sw.disabled = false;
        if (err?.error !== 'cancelled')
          showToast(t('prot.save_failed', 'Could not change it: {error}', { error: err?.message || '' }), 'error');
      }
    });
  });
}

export async function renderProtectionJobs(card) {
  let data;
  try {
    data = await api.get('/api/protection/jobs');
  } catch {
    card.remove(); // no right to see it
    return;
  }
  const jobs = data.jobs || [];
  const hasActiveProtection = jobs.some(
    (j) =>
      ['offsite', 'backup', 'replication', 'snapshot'].includes(j.kind) || (j.kind === 'scrub' && j.status !== 'off')
  );
  if (!hasActiveProtection) {
    card.innerHTML = html`<h4 class="prot-title" aria-level="3">${t('prot.title', 'What protects your data')}</h4>
      <div class="prot-empty-card">
        <div class="prot-empty-text">
          <strong class="prot-empty-title">${t('prot.no_offsite_title', 'No off-site copy configured')}</strong>
          <span class="prot-empty-desc">${t('prot.no_offsite_desc', 'Use Protect this Kiboto above for guided nightly backups, or add a destination in Copies elsewhere.')}</span>
        </div>
        <button type="button" class="btn-pill-toggle is-small" data-settings-open="backup/copies">${t('prot.open_copies', 'Open Copies elsewhere')}</button>
      </div>`;
  } else {
    const foot = jobs.some((j) => j.kind === 'scrub')
      ? html`<span class="prot-foot-note">${t('setb.scrub_elsewhere', 'The monthly check of each pool is turned on or off under Settings › Storage.')}</span>
          <button type="button" class="btn-pill-toggle is-small" data-settings-open="storage">${t('mgmt.sidebar_storage', 'Storage')}</button>`
      : '';
    card.innerHTML = html`<h4 class="prot-title" aria-level="3">${t('prot.title', 'What protects your data')}</h4>${jobsHtml(jobs, { foot })}`;
  }
  card.querySelectorAll('[data-settings-open]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = /** @type {HTMLElement} */ (btn).dataset.settingsOpen || 'storage';
      /** @type {any} */ (window).openManagementSection?.(`settings/${target}`);
    });
  });
}

/** One pool's monthly check: its name, how it stands, when it last ran, and its switch where Kiboto runs it. */
function scrubRowHtml(j, single) {
  const last = j.last_ok
    ? t('setcv.last_check', 'Last check: {when}', { when: formatDateTime(Number(j.last_ok) * 1000) })
    : '';
  const said = [single ? '' : j.name, label(STATUS, j.status), whyText(j), last].filter(Boolean).join(' · ');
  return html`<li class="sth-scrub" data-tone="${j.status === 'ok' ? 'ok' : j.status === 'off' ? 'idle' : 'warn'}"><span class="sth-scrub-said">${said}</span>${single ? '' : toggleHtml(j)}</li>`;
}

/** The days the monthly check can run on (setcv-b): 30 days after the last check (as before the
 *  choice existed), the first Saturday or Sunday of the month, or a day of the month. */
export function whenDays(saved = 'rolling') {
  const days = [
    ['rolling', t('setcv.after_last', '30 days after the last check')],
    ['first-sat', t('setcv.first_sat', 'First Saturday')],
    ['first-sun', t('setcv.first_sun', 'First Sunday')],
    ...['1', '15', saved]
      .filter((d, i, all) => /^\d+$/.test(d) && all.indexOf(d) === i)
      .map((d) => [d, t('setcv.month_day', 'Day {n} of the month', { n: d })]),
  ];
  return days;
}

/** An hour of the day in the reader's way of writing times (03:00, 3:00 AM). */
const hourText = (h) => formatTime(new Date(2026, 0, 1, Number(h), 0));

/** "First Sunday, 02:00": when the checks run, said in a line; today's default keeps its words. */
export function whenText(when) {
  const day = String(when?.day || 'rolling');
  const hour = Number.isInteger(when?.hour) ? when.hour : 3;
  if (day === 'rolling' && hour === 3) return t('setcv.scrub_when', 'Once a month, at night');
  const name = whenDays(day).find(([d]) => d === day)?.[1] || day;
  return `${name}, ${hourText(hour)}`;
}

/** The When row: the line, and two lists to change it for whoever may (storage:admin, backup-needs.js). */
function whenHtml(when) {
  const day = String(when?.day || 'rolling');
  const hour = Number.isInteger(when?.hour) ? when.hour : 3;
  const label = t('setcv.when', 'When');
  return html`<div class="sth-field sth-when-row"><span>${label}</span><span class="sth-when-said">${whenText(when)}</span>
    <span class="sth-when" data-scrub-when>
      <select data-when-day aria-label="${label}: ${t('phs.day', 'Day')}">${whenDays(day).map(
        ([v, words]) => html`<option value="${v}" ${v === day ? 'selected' : ''}>${words}</option>`
      )}</select>
      <select data-when-hour aria-label="${label}: ${t('tp.hour', 'Hour')}">${Array.from(
        { length: 24 },
        (_, h) => html`<option value="${h}" ${h === hour ? 'selected' : ''}>${hourText(h)}</option>`
      )}</select>
    </span></div>`;
}

/** Saves a new day or hour; on a refusal the lists go back to what was saved. */
function wireWhen(card, redraw) {
  const day = /** @type {HTMLSelectElement | null} */ (card.querySelector('[data-when-day]'));
  const hour = /** @type {HTMLSelectElement | null} */ (card.querySelector('[data-when-hour]'));
  if (!day || !hour) return;
  const save = async () => {
    day.disabled = hour.disabled = true;
    try {
      await api.put('/api/protection/scrub-schedule', { day: day.value, hour: Number(hour.value) });
    } catch (err) {
      showToast(t('prot.save_failed', 'Could not change it: {error}', { error: err?.message || '' }), 'error');
    }
    await redraw();
  };
  day.addEventListener('change', save);
  hour.addEventListener('change', save);
}

/**
 * Settings › Storage › Keeping drives well (setcv-a): the monthly health check of each pool, its
 * switch (in the card's head when there is one pool), when it runs (setcv-b: a day and an hour the
 * household picks, where Kiboto runs the checks) and when it last ran. Hidden for someone who may not
 * see the list, and where no pool can be checked.
 */
export async function renderScrubCard(card = document.getElementById('storage-scrub-card')) {
  if (!card) return false;
  let data;
  try {
    data = await api.get('/api/protection/jobs');
  } catch {
    card.hidden = true; // no right to see it
    return false;
  }
  const checks = (data.jobs || []).filter((j) => j.kind === 'scrub');
  card.hidden = !checks.length;
  if (!checks.length) return false;
  const single = checks.length === 1;
  // where Kiboto runs the checks itself (not the host, not without its tools), their day can be chosen
  const ours = checks.some((j) => j.status !== 'host_owned' && j.status !== 'unavailable');
  card.innerHTML = html`<div class="sth-card-head"><h4 class="sth-card-title" id="scrub-title">${t('setb.scrub_title', 'Monthly health check')}</h4>${single ? toggleHtml(checks[0]) : ''}</div>
    <p class="sth-muted">${t('setb.scrub_desc', 'Reads every drive of a pool once a month and repairs what it can. It wakes the drives while it runs.')}</p>
    ${ours ? whenHtml(data.scrub_when) : html`<p class="sth-field"><span>${t('setcv.when', 'When')}</span><span>${t('setcv.scrub_when', 'Once a month, at night')}</span></p>`}
    <ul class="sth-scrubs">${checks.map((j) => scrubRowHtml(j, single))}</ul>`;
  import('../backup-needs.js').then((m) => m.applyNeeds(card)).catch(() => {}); // the switch needs storage:admin (SET-21, B9)
  wireScrubSwitches(card, () => renderScrubCard(card));
  wireWhen(card, () => renderScrubCard(card));
  return true;
}

export async function installProtectionJobs(mount) {
  if (!mount) return;
  let card = document.getElementById(CARD_ID);
  if (!card) {
    card = document.createElement('section');
    card.id = CARD_ID;
    card.className = 'digest-card';
    mount.appendChild(card);
  }
  await renderProtectionJobs(card);
}
