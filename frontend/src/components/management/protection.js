/**
 * Protection jobs (B12a, REL-12): backups, snapshots and monthly scrubs in one list, each with
 * whether it is fine, failed, overdue, run by the host, or off. The monthly check's switch lives on
 * Storage › Drive care (setui-b: one place for each setting); Backup's list links there.
 */
import { api } from '../../api.js';
import { t } from '../../i18n.js';
import { html } from '../../html.js';
import { formatDateTime } from '../../format.js';
import { showToast } from '../../toast.js';

const CARD_ID = 'protection-jobs-card';

const KIND = {
  backup: () => t('prot.kind_backup', 'Backup'),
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
  return html`<input type="checkbox" role="switch" data-scrub-pool="${j.id}" aria-label="${name}" ${j.enabled ? 'checked' : ''}>`;
}

/** The reason under a state, said once and in the page's language: the server's English reason for a
 *  monthly check that is off repeated the word ("Off off: a scrub spins up…", Backup B12). */
export function whyText(j) {
  if (j.kind === 'scrub' && j.status === 'off') {
    return j.why && j.why !== 'off' ? t('prot.scrub_off_why', 'Turning it on wakes the disks once a month.') : '';
  }
  return j.why || '';
}

export function jobsHtml(jobs, { switches = false } = {}) {
  if (!jobs.length)
    return html`<p class="kb-muted">${t('prot.none', 'Nothing protects your data yet. Set up a backup below.')}</p>`;
  return html`<table class="kb-table prot-table"><thead><tr><th>${t('prot.what', 'What')}</th><th>${t('prot.name', 'Name')}</th>
    <th>${t('prot.state', 'State')}</th><th>${t('prot.last_ok', 'Last success')}</th><th></th></tr></thead>
    <tbody>${jobs.map(
      (j) => html`<tr class="prot-row prot-${j.status}"><td>${label(KIND, j.kind)}</td><td>${j.name}</td>
        <td><span class="prot-status">${label(STATUS, j.status)}</span>${whyText(j) ? html` <small class="kb-muted">${whyText(j)}</small>` : ''}</td>
        <td>${j.last_ok ? formatDateTime(Number(j.last_ok) * 1000) : '—'}</td><td>${switches ? toggleHtml(j) : ''}</td></tr>`
    )}</tbody></table>`;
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
  const checks = jobs.some((j) => j.kind === 'scrub')
    ? html`<p class="kb-muted">${t('setb.scrub_elsewhere', 'The monthly check of each pool is turned on or off under Storage › Drive care.')}
        <button type="button" class="btn-pill-toggle is-small" data-settings-open="storage/care">${t('setb.open_drive_care', 'Open Drive care')}</button></p>`
    : '';
  card.innerHTML = html`<h4 class="my-alerts-title" aria-level="3">${t('prot.title', 'What protects your data')}</h4>${jobsHtml(jobs)}${checks}`;
  card
    .querySelector('[data-settings-open]')
    ?.addEventListener('click', () => /** @type {any} */ (window).openManagementSection?.('settings/storage/care'));
}

/**
 * Storage › Drive care: each pool's monthly check for errors and its switch (it was in Backup's
 * More). Hidden for someone who may not see the list, and where no pool can be checked.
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
  card.innerHTML = html`<div class="sec-row"><span class="sec-row-sm-bold-strong">${t('setb.scrub_title', 'Monthly check for errors')}</span></div>
    <p class="kb-muted">${t('setb.scrub_desc', 'Reads every drive of a pool once a month and repairs what it can. It wakes the drives while it runs.')}</p>
    ${jobsHtml(checks, { switches: true })}`;
  import('../backup-needs.js').then((m) => m.applyNeeds(card)).catch(() => {}); // the switch needs storage:admin (SET-21, B9)
  wireScrubSwitches(card, () => renderScrubCard(card));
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
