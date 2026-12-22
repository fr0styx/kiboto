/**
 * The library's words and states (VM redesign, 9 Dec): one plain sentence of free room instead of
 * processor jargon (audit problem 10), the placeholders shown while the first read is on its way and
 * the error with Try again when it fails (11). The numbers for experts stay in "Details for experts".
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatDate, formatDateTime } from '../../format.js';

const SKELETONS = 3;

/**
 * The markup of the window's load state.
 * @param {'loading' | 'error' | 'ready'} state
 * @param {string} [error]
 */
export function loadStateHtml(state, error = '') {
  if (state === 'loading') {
    return String(html`<div class="vmx-grid vmx-skel-grid" aria-busy="true">
      <span class="sr-only">${t('vmpg.loading', 'Loading the virtual machines…')}</span>
      ${Array.from({ length: SKELETONS }, () => html`<div class="vmx-card kb-box vmx-skel" aria-hidden="true"><span class="kb-skeleton vmx-skel-line"></span><span class="kb-skeleton vmx-skel-shot"></span><span class="kb-skeleton vmx-skel-line is-short"></span></div>`)}
    </div>`);
  }
  if (state === 'error') {
    return String(html`<div class="vmx-note is-warn vmx-load-error" role="alert">
      <p>${t('vmpg.load_failed', 'The virtual machines could not be read: {error}', { error: error || '—' })}</p>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-vm-retry>${t('vmpg.try_again', 'Try again')}</button>
    </div>`);
  }
  return '';
}

/** One sentence: how much memory is free for machines (empty when the server sent no figure). */
export function roomWords(mem) {
  const free = typeof mem?.safe_headroom_gb === 'number' ? mem.safe_headroom_gb : null;
  if (free === null) return '';
  if (free <= 0) return t('vmpg.room_none', 'No memory is free for another machine right now.');
  return t('vmpg.room', '{free} GB of memory is free for machines.', { free });
}

/** How the processors are shared, in words, with its tone. */
export function cpuNote(status) {
  if (status === 'nominal')
    return {
      tone: 'ok',
      text: t('vmpg.cpu_ok', 'Each processor given to a machine has a thread of this Kiboto to itself.'),
    };
  if (status === 'moderate_overcommit')
    return {
      tone: 'warn',
      text: t(
        'vmpg.cpu_shared',
        "Machines share this Kiboto's processors: when several are busy at once, they wait a little."
      ),
    };
  if (status !== 'heavy_overcommit') return { tone: '', text: '' };
  return {
    tone: 'crit',
    text: t(
      'vmpg.cpu_heavy',
      "Machines share this Kiboto's processors heavily: run together only machines that are mostly idle."
    ),
  };
}

/**
 * What the library says about backups, from the backup list (GET /api/vms/backups) and the plans
 * (GET /api/vms/backup-plans): each machine's newest copy (epoch seconds) and which machines have
 * one or are in a plan.
 * @param {any} backups
 * @param {any} plans
 * @returns {{ last: Map<string, number>, covered: Set<string>, count: Map<string, number> }}
 */
export function backupFacts(backups, plans) {
  const last = new Map();
  const covered = new Set();
  /** @type {Map<string, number>} how many backups each machine has (its page's Backups tab) */
  const count = new Map();
  for (const b of Array.isArray(backups?.backups) ? backups.backups : [])
    if (b?.vm_id) count.set(String(b.vm_id), (count.get(String(b.vm_id)) || 0) + 1);
  const note = (id, at) => {
    if (!id) return;
    covered.add(String(id));
    const n = Number(at) || 0;
    if (n && n > (last.get(String(id)) || 0)) last.set(String(id), n);
  };
  for (const b of Array.isArray(backups?.backups) ? backups.backups : []) note(b?.vm_id, b?.created_at);
  for (const p of Array.isArray(plans?.plans) ? plans.plans : [])
    for (const m of Array.isArray(p?.machines) ? p.machines : []) note(m?.id, m?.last_ok);
  return { last, covered, count };
}

/** "2 machines have no backup": the line under the virtualization words, or '' when every one has. */
export function noBackupWords(vms, facts) {
  if (!facts || !Array.isArray(vms)) return '';
  const n = vms.filter((v) => !facts.covered.has(String(v.id))).length;
  if (!n) return '';
  return n === 1
    ? t('vmcv.no_backup_one', '1 machine has no backup')
    : t('vmcv.no_backup', '{vms} machines have no backup', { vms: n });
}

/** When a backup was made, short: the weekday and time within a week, else the date. */
export function whenShort(epoch, now = Date.now()) {
  const ms = Number(epoch) * 1000;
  if (!ms) return '';
  const week = now - ms < 6 * 86400 * 1000;
  return week
    ? formatDateTime(ms, { weekday: 'short', hour: '2-digit', minute: '2-digit' }, '')
    : formatDate(ms, { day: 'numeric', month: 'short' }, '');
}
