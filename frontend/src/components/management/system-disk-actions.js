/** On-demand, administrator-only OS disk and recovery actions. The service
 * rechecks the password, inventory, disk health and operation at execution. */
import { api } from '../../api.js';
import { formatBytes } from '../../format.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { serverSaid } from '../../server-text.js';

await loadTexts('diskops');
const pair = '/api/system/disk/pair';
const reset = '/api/system/reset';
const size = (n) => formatBytes(n, { si: true, decimals: 1 });
const actions = () => ({
  add: t('sysdisk.manage_add', 'Add mirror'),
  move: t('sysdisk.manage_move', 'Move Kiboto'),
  remove: t('sysdisk.manage_remove', 'Remove disk'),
  stop: t('sysdisk.manage_stop', 'Stop move'),
  reset: t('sysdisk.manage_reset', 'Reset and restart'),
});
const notes = () => ({
  add: t('sysdisk.manage_addnote', 'Kiboto will keep a copy of the system on this disk. You still need backups.'),
  move: t('sysdisk.manage_movenote', 'Kiboto will copy the system and restart. The original disk stays intact.'),
  remove: t('sysdisk.manage_removenote', 'Kiboto will run on the other disk alone.'),
  stop: t(
    'sysdisk.manage_stopnote',
    'Stopping can erase the unfinished copy on this disk. The original disk stays intact.'
  ),
});
const reasons = () => ({
  system: t('sysdisk.why_system', 'System disk'),
  in_use: t('sysdisk.why_in_use', 'In use'),
  pool: t('sysdisk.why_pool', 'Part of a storage pool'),
  locked: t('sysdisk.why_locked', 'Encrypted disk'),
  no_list: t('sysdisk.why_no_list', 'Could not verify pool membership'),
  far: t('sysdisk.why_far', 'Remote disk'),
  usb: t('sysdisk.why_usb', 'USB or removable drive'),
  readonly: t('sysdisk.why_readonly', 'Read-only disk'),
  no_serial: t('sysdisk.why_no_serial', 'No serial number'),
  same_serial: t('sysdisk.why_same_serial', 'Duplicate serial number'),
  blocks: t('sysdisk.why_blocks', 'Different sector size'),
  small: t('sysdisk.why_small', 'Too small'),
  no_answer: t('sysdisk.why_no_answer', 'Disk did not respond'),
});
const reasonFor = (disk) => (disk?.why && reasons()[disk.why]) || t('sysdisk.manage_unavailable', 'Unavailable');
const desc = (d) => [d.model, d.id, ...(d.on_it?.names || []), d.size > 0 && size(d.size)].filter(Boolean).join(' · ');
const button = (cmd, label, idx = -1) =>
  html`<button type="button" data-maintain="${cmd}" data-which="${idx}" class="btn-pill-toggle">${label}</button>`;
const note = (msg) => html`<p class="sth-muted">${msg}</p>`;
const head = (text) => html`<h3 class="sth-card-title" tabindex="-1">${text}</h3>`;
const active = (s) => s?.state === 'healthy' && !!s.id && !s.out && !s.errors;
const goodPair = (data) =>
  data.state === 'two' && data.disks?.length === 2 && data.disks.every(active) && data.disks[0].id !== data.disks[1].id;

function optionsFor(data, disk, member) {
  if (data.bios || !disk?.id || data.cannot || data.waits || data.job || data.left || data.moved?.unwell) return [];
  if (member) return goodPair(data) ? ['remove'] : [];
  if (
    disk.why !== '' ||
    !disk.seen ||
    'kiboto' in disk ||
    disk.id === data.away ||
    disk.on_it?.what === 'twin' ||
    !Array.isArray(data.others) ||
    data.others.filter((d) => d.id === disk.id).length !== 1 ||
    data.disks?.some((d) => d.id === disk.id)
  )
    return [];
  if (data.state === 'one' && data.disks.length === 1 && active(data.disks[0])) return ['add', 'move'];
  if (data.state === 'failed' && data.disks.length === 2 && data.disks.filter(active).length === 1) return ['add'];
  return [];
}

function disks(data, member) {
  const items = member ? data.disks : data.others;
  const states = {
    healthy: t('sysdisk.manage_healthy', 'Healthy'),
    missing: t('sysdisk.manage_missing', 'Missing'),
    errors: t('sysdisk.manage_failed', 'Needs attention'),
    filling: t('sysdisk.manage_busy', 'Work in progress'),
  };
  if (!items?.length) return '';
  return html`<strong>${member ? t('sysdisk.manage_active', 'In use by Kiboto') : t('sysdisk.manage_more', 'Other disks')}</strong><ul class="sdk-rows">${items.map(
    (disk, i) => {
      const options = optionsFor(data, disk, member);
      const status = member
        ? states[disk.state] || t('sysdisk.manage_unsure', 'Health unknown')
        : options.length
          ? ''
          : reasonFor(disk);
      return html`<li><span><strong>${desc(disk) || t('sysdisk.manage_unavailable', 'Unavailable')}</strong>${status ? note(status) : ''}</span>
 ${options.length ? html`<span class="sdk-actions">${options.map((k) => button(k, actions()[k], i))}</span>` : ''}</li>`;
    }
  )}</ul>`;
}

const canStop = (job) =>
  job?.kind === 'move' && job.id && ['clear', 'format', 'first', 'check', 'ready'].includes(job.step);
function inventory(data, bytes) {
  const job = data.job;
  return html`${head(t('sysdisk.manage_title', 'System disks'))}
 ${data.left ? note(t('sysdisk.manage_original', 'Kiboto started from the original disk. Check the boot order before making changes.')) : data.moved?.unwell ? note(t('sysdisk.manage_unwell', 'The new disk did not pass its startup check. Keep the original disk.')) : data.cannot === 'bios' || data.bios ? note(t('sysdisk.manage_bios', 'Mirrors and moves require UEFI. This machine started in legacy BIOS mode.')) : data.waits === 'reset' ? note(t('sysdisk.manage_pending', 'Settings will reset at the next restart.')) : data.cannot || data.waits ? note(t('sysdisk.manage_wait', 'No changes are available right now. Check disk health and try again.')) : ''}
 ${
   job
     ? html`<div role="status"><strong>${actions()[job.kind] || t('sysdisk.manage_title', 'System disks')} · ${job.failed ? t('sysdisk.manage_failed', 'Needs attention') : t('sysdisk.manage_busy', 'Work in progress')}</strong>
 ${note(desc(job))}${job.failed ? note(t('sysdisk.manage_interrupted', 'Work stopped. Check disk health and the system log before trying again.')) : ''}${job.both ? note(t('sysdisk.manage_together', 'Keep both disks connected. Some data has only one copy.')) : ''}
 ${job.total > 0 && job.done >= 0 ? html`<p>${size(job.done)} / ${size(job.total)}</p>` : ''}
 ${canStop(job) ? button('stop', t('sysdisk.manage_stop', 'Stop move')) : ''}</div>`
     : ''
 }
 ${data.old_copies ? note(t('sysdisk.manage_oldcopies', 'Earlier system copies may need both disks to start.')) : ''}${disks(data, true)}${disks(data, false)}
 ${
   data.state === 'one' &&
   !data.job &&
   !data.bios &&
   !data.cannot &&
   !data.waits &&
   !data.left &&
   !data.moved?.unwell &&
   active(data.disks?.[0])
     ? bytes == null
       ? button('measure', t('sysdisk.manage_measure', 'Calculate copy size'))
       : html`<p>${t('sysdisk.manage_size', 'To copy')} · ${size(bytes)}</p>`
     : ''
 }
 <div class="sdk-actions">${button('close', t('sysdisk.manage_back', 'Back'))}${button('disks', t('sysdisk.manage_again', 'Refresh'))}</div>`;
}

function resetReview(data, copied) {
  if (data.phase === 'asked')
    return html`${head(t('sysdisk.manage_new', 'Reset settings'))}${note(t('sysdisk.manage_pending', 'Settings will reset at the next restart.'))}${button('undo', t('sysdisk.manage_undo', 'Cancel reset'))}${button('close', t('sysdisk.manage_back', 'Back'))}`;
  const blocked =
    data.cannot ||
    data.stands_in ||
    data.left?.length ||
    !/^[a-f0-9]{128}$/.test(data.mark) ||
    !['', 'done'].includes(data.phase);
  const extra = [...(data.unknown || []), ...(data.left || [])];
  const names = new Map([
    ['papers', t('sysdisk.manage_papers', 'Scanned documents')],
    ['written', t('sysdisk.manage_written', 'App stacks and scripts')],
    ['backgrounds', t('sysdisk.manage_backgrounds', 'Wallpapers')],
    ['friends', t('sysdisk.manage_friends', 'Links to other Kiboto systems')],
    ['logs', t('sysdisk.manage_logs', 'Logs')],
  ]);
  const omitted = (data.left_out || []).map((key) => names.get(key) || key);
  return html`${head(t('sysdisk.manage_new', 'Reset settings'))}${note(t('sysdisk.manage_gone', 'Accounts, app registrations, settings and history will be removed. You will set up Kiboto again.'))}
 <ul class="sdk-rows">
 <li><strong>${t('sysdisk.manage_accounts', 'Accounts')}</strong>${data.people}</li>
 <li><strong>${t('sysdisk.manage_apps', 'Apps')}</strong>${data.apps}</li>
 <li><strong>${t('sysdisk.manage_copies', 'System and settings copies')}</strong>${data.copies + data.old_copies}</li>
 </ul>
 ${note(t('sysdisk.manage_stay', 'Files, pools, machines and saved app data stay on disk. Some data will be kept separately for recovery.'))}
 <ul class="sdk-rows"><li><strong>${t('sysdisk.manage_machines', 'Machines')}</strong>${data.light + data.machines}</li></ul>
 ${omitted.length ? html`<p><strong>${t('sysdisk.manage_outside', 'The settings backup may leave out files in these groups')}</strong> · ${omitted.join(', ')}</p>` : ''}
 ${extra.length ? html`<p>${t('sysdisk.manage_other', 'Items to review')} · ${extra.join(', ')}</p>` : ''}
 ${
   blocked
     ? note(
         data.left?.length
           ? t(
               'sysdisk.manage_mounted',
               'Kiboto cannot set these items aside. Check for mounted folders before resetting.'
             )
           : t('sysdisk.manage_wait', 'No changes are available right now. Check disk health and try again.')
       )
     : copied.length
       ? html`<p role="status">${t('sysdisk.manage_verified', 'Verified backup')} · ${copied.join(', ')}</p>${confirmForm('reset')}`
       : data.pools?.length
         ? html`${note(t('sysdisk.manage_need', 'A verified settings backup on a storage pool is required. Check that a pool is available.'))}${button('copy', t('sysdisk.manage_copy', 'Back up and verify settings'))}`
         : html`${note(t('sysdisk.manage_no_pool', 'No storage pool is available yet for the required settings backup. Create a storage pool first, or open Settings backup to save a copy to your computer.'))}<div class="sdk-actions">${button('open-storage', t('sysdisk.manage_make_pool', 'Create a storage pool'))}${button('open-backup', t('sysdisk.manage_dl_backup', 'Settings backup'))}</div>`
 }
 ${copied.length ? '' : button('close', t('sysdisk.manage_back', 'Back'))}`;
}

function confirmForm(cmd, disk = null) {
  return html`<form class="sdk-ask">
 ${
   disk
     ? html`${head(actions()[cmd])}<strong>${desc(disk)}</strong>
 ${cmd === 'stop' ? '' : html`<strong data-tone="warn">${t('sysdisk.manage_warning', 'Everything on the selected disk will be erased.')}</strong>`}
 ${['add', 'move'].includes(cmd) && disk.on_it?.what !== 'nothing' ? note(t('sysdisk.manage_existing', 'This disk may contain files or another system. Check the labels before continuing.')) : ''}
 ${note(notes()[cmd])}`
     : ''
 }
 <label class="sdk-consent"><input type="checkbox" required><span>${disk ? t('sysdisk.manage_agree', 'I checked the disk and understand what will be erased.') : t('sysdisk.manage_accept', 'I understand what will be removed and that Kiboto will restart.')}</span></label>
 <label>${t('sysdisk.manage_password', 'Your administrator password')}<input type="password" class="tz-text-input" required maxlength="256" autocomplete="current-password"></label>
 <div class="sdk-actions">${button('close', t('sysdisk.manage_cancel', 'Cancel'))}<button type="submit" class="btn-pill-toggle is-danger">${actions()[cmd]}</button></div>
 </form>`;
}
export function mountDiskActions(root) {
  let data = null;
  let copied = [];
  let bytes = null;
  let locked = false;
  let selected = null;
  let timer;
  const cleanupNote = root.closest('.sdk-page')?.querySelector('.sdk-stays')?.closest('.sth-card');
  const context = (open) => {
    if (cleanupNote) cleanupNote.hidden = open;
  };
  let focus = 'disks';
  const render = (content, moveFocus = true) => {
    clearTimeout(timer);
    root.innerHTML = String(content);
    if (moveFocus) root.querySelector('h3,button')?.focus();
  };
  const home = (refocus = false) => {
    context(false);
    selected = null;
    data = null;
    bytes = null;
    copied = [];
    render(
      html`${head(t('sysdisk.manage_title', 'System disks'))}${note(t('sysdisk.manage_summary', 'Add a second disk or move Kiboto to another drive.'))}${button('disks', t('sysdisk.manage_review', 'Review disks'))}
   ${head(t('sysdisk.manage_new', 'Reset settings'))}${note(t('sysdisk.manage_resetinfo', 'Review what will change before resetting this machine.'))}${button('review', t('sysdisk.manage_preview', 'Review reset'))}`,
      false
    );
    if (refocus) root.querySelector(`[data-maintain="${focus}"]`)?.focus();
  };
  const request = async (fn, silent = false) => {
    if (locked) return;
    locked = true;
    clearTimeout(timer);
    context(true);
    if (!silent) render(html`<p role="status">${t('sysdisk.manage_working', 'Checking…')}</p>`, false);
    try {
      await fn();
    } catch (err) {
      selected = null;
      copied = [];
      const why =
        serverSaid(err?.body, err?.body?.detail || err?.message || '') ||
        t('sysdisk.manage_error', 'Could not confirm the result. Refresh before trying again.');
      render(html`<p role="alert">${why}</p>${button('close', t('sysdisk.manage_back', 'Back'))}`);
    } finally {
      locked = false;
    }
  };
  async function readDisks(silent = false) {
    focus = 'disks';
    selected = null;
    bytes = null;
    data = await api.get(pair, { cache: 'no-store' });
    const focusing = silent && root.querySelector('h3:focus');
    render(inventory(data, null), !silent);
    if (focusing) root.querySelector('h3')?.focus({ preventScroll: true });
    if (data.job && !data.job.failed) {
      const refresh = () => {
        if (!root.isConnected) return;
        if (document.hidden || root.querySelector('button:focus, input:focus') || !root.getClientRects().length) {
          timer = setTimeout(refresh, 5000);
          return;
        }
        request(() => readDisks(true), true);
      };
      timer = setTimeout(refresh, 5000);
    }
  }
  async function readReset() {
    focus = 'review';
    selected = null;
    copied = [];
    data = await api.get(reset, { timeout: 0, cache: 'no-store' });
    render(resetReview(data, []));
  }
  root.addEventListener('click', (e) => {
    const b = e.target.closest('[data-maintain]');
    if (!b || locked) return;
    const cmd = b.dataset.maintain;
    if (cmd === 'close') return home(true);
    if (cmd === 'disks') return request(() => readDisks());
    if (cmd === 'review') return request(readReset);
    if (cmd === 'open-storage')
      return void (/** @type {any} */ (window).openManagementSection?.('settings/storage/storage'));
    if (cmd === 'open-backup')
      return void (/** @type {any} */ (window).openManagementSection?.('settings/backup/settings'));
    if (cmd === 'undo')
      return request(async () => {
        await api.post(reset + '/cancel', {});
        await readReset();
      });
    if (cmd === 'copy')
      return request(async () => {
        const saved = await api.post(reset + '/copy', {}, { timeout: 0 });
        if (
          !Array.isArray(saved.copied) ||
          !saved.copied.length ||
          !Array.isArray(saved.failed) ||
          saved.failed.length ||
          new Set(saved.copied).size !== saved.copied.length ||
          saved.copied.length !== data.pools.length ||
          !data.pools.every((p) => saved.copied.includes(p)) ||
          !saved.copied.every((p) => data.pools.includes(p))
        ) {
          render(
            html`<p role="alert">${t('sysdisk.manage_need', 'A verified settings backup on a storage pool is required. Check that a pool is available.')}</p>${button('review', t('sysdisk.manage_again', 'Refresh'))}${button('close', t('sysdisk.manage_back', 'Back'))}`
          );
          return;
        }
        copied = saved.copied;
        selected = { cmd: 'reset' };
        render(resetReview(data, copied));
      });
    if (cmd === 'measure')
      return request(async () => {
        bytes = (await api.get(pair + '/measure', { timeout: 0, cache: 'no-store' })).bytes;
        if (!Number.isSafeInteger(bytes) || bytes <= 0) throw new Error();
        render(inventory(data, bytes));
      });
    const member = cmd === 'remove';
    const d = cmd === 'stop' ? data.job : (member ? data.disks : data.others)?.[Number(b.dataset.which)];
    if (cmd === 'stop' ? !canStop(d) : !optionsFor(data, d, member).includes(cmd)) return;
    selected = { cmd, disk: d };
    render(confirmForm(cmd, d));
  });
  root.addEventListener('submit', (e) => {
    e.preventDefault();
    if (locked || !selected || !e.target.reportValidity()) return;
    const { cmd, disk } = selected;
    const field = e.target.querySelector('input[type="password"]');
    const current_password = field.value;
    field.value = '';
    if (!current_password) return;
    selected = null;
    const body =
      cmd === 'reset'
        ? { current_password, seen: data.mark, copied, without_copy: false }
        : { disk: disk.id, current_password, ...(cmd === 'move' || cmd === 'add' ? { seen: disk.seen } : {}) };
    request(async () => {
      const result = await api.post(cmd === 'reset' ? reset : pair + '/' + cmd, body, { confirmed: true, timeout: 0 });
      if (cmd === 'reset') {
        render(
          html`<p role="status">${result.restarts ? t('sysdisk.manage_received', 'Request accepted. Check progress before doing anything else.') : t('sysdisk.manage_pending', 'Settings will reset at the next restart.')}</p>${button('review', t('sysdisk.manage_again', 'Refresh'))}`
        );
      } else await readDisks();
    });
  });
  home();
}
