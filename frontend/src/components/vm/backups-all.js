/**
 * Backups of all machines (VMBackupsAll board): a page of the Virtual Machines window. One card per
 * machine with its state and backup plan, Back up now with its progress (a running machine keeps
 * running), its two newest backups and the older ones folded; a deleted machine keeps its card. A
 * backup's Restore… opens a side panel that starts on "As a new machine" (it changes nothing that
 * exists); "Put it back as it was then" is one tap away, greyed while the machine runs.
 */
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes, formatDate, formatDateTime } from '../../format.js';
import { showToast, showConfirmToast, showDangerConfirm } from '../../toast.js';
import { vmState } from './state.js';
import { closeMachinePage, hideOtherPages, openMachinePage, setLibraryHidden } from './page.js';
import { backupList } from './backups.js';
import { scheduleWords, testWords } from './backup-plans.js';
import { followVmJob } from './jobs.js';
import { osHue, osLetter } from './card.js';
import { bindMenu, menuHtml } from './menu.js';
import { mayManageVms } from './rights.js';
import { isOff } from './power.js';
import { nameFieldOk, nameRuleHtml, stateBadge } from './words.js';

const SHOWN = 2; // the newest backups of a machine in sight; the older ones fold

const bs = {
  backups: /** @type {any[]} */ ([]),
  plans: /** @type {any[]} */ ([]),
  open: new Set(), // machines whose older backups are unfolded
  panel: '', // the backup the side panel restores
  how: 'new',
  name: '',
  going: /** @type {Record<string, number | null>} */ ({}), // machines backing up now: percent
  loaded: false,
};

const root = () => /** @type {HTMLElement | null} */ (document.getElementById('vm-backups'));
const ms = (b) => Number(b?.created_at) * 1000 || 0;
const when = (b) =>
  formatDateTime(
    ms(b),
    { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' },
    b?.created_at_iso || '—'
  );
const sizeOf = (b) => (b?.size_bytes ? formatBytes(b.size_bytes) : String(b?.size_formatted || ''));

/**
 * The cards: the machines that have a backup (existing ones in the list's order), then deleted ones.
 * @returns {{ id: string, name: string, vm: any, backups: any[] }[]}
 */
export function groupBackups(backups, vms = vmState.list) {
  const by = new Map();
  for (const b of [...(backups || [])].sort((x, y) => ms(y) - ms(x))) {
    const id = String(b.vm_id || b.vm_name || '');
    if (!by.has(id)) by.set(id, []);
    by.get(id).push(b);
  }
  const out = [];
  for (const vm of vms || [])
    if (by.has(String(vm.id))) out.push({ id: String(vm.id), name: vm.name, vm, backups: by.get(String(vm.id)) });
  for (const [id, list] of by)
    if (!out.some((g) => g.id === id)) out.push({ id, name: list[0].vm_name || id, vm: null, backups: list });
  return out;
}

/** The plan that backs a machine up, if one does. */
export const planOf = (id, plans = bs.plans) =>
  (plans || []).find((p) => (p.machines || []).some((m) => String(m.id) === String(id))) || null;

/** How a backup was made, in words. */
export function madeWords(b, orphan = false) {
  if (orphan) return t('vmba.before_del', 'Made before it was deleted');
  const c = String(b?.consistency || '');
  if (c === 'stopped') return t('vmba.made_off', 'Made while it was off');
  if (c === 'snapshot_frozen') return t('vmba.made_frozen', 'Made while it ran, its files held still');
  if (c) return t('vmba.made_on', 'Made while it ran');
  return '';
}

/** A free name for a backup restored as new: "Ubuntu desktop (13 Dec)", then "… 2". */
export function restoredAs(b, vms = vmState.list) {
  const who = String(b?.vm_name || b?.vm_id || t('vmm.appliance', 'Virtual machine'));
  const day = ms(b) ? formatDate(ms(b), { day: 'numeric', month: 'short' }, '') : '';
  const base = (day ? `${who} (${day})` : who).slice(0, 60);
  const taken = new Set((vms || []).map((v) => String(v.name).toLowerCase()));
  let name = base;
  for (let i = 2; taken.has(name.toLowerCase()); i += 1) name = `${base} ${i}`;
  return name;
}

const DOTS = raw(
  '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>'
);
const BOX = raw(
  '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><path d="M4 5h16v4H4z M5 9v10h14V9 M10 13h4"/></svg>'
);
const BACK = raw(
  '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M15 18l-6-6 6-6"/></svg>'
);
const INFO = raw(
  '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M12 11v5 M12 8h0"/></svg>'
);

function rowHtml(b, g, manage) {
  const orphan = !g.vm;
  return html`<li class="vmba-row${bs.panel === b.id ? ' is-picked' : ''}" data-bk="${b.id}">
    <span class="vmba-box">${BOX}</span>
    <strong class="vmba-when">${when(b)}</strong>
    <span class="vmba-size">${sizeOf(b)}</span>
    <span class="vmba-made" data-tone="${orphan ? 'plain' : 'ok'}"><i class="vmx-dot" aria-hidden="true"></i>${madeWords(b, orphan)}</span>
    ${
      manage
        ? html`<button type="button" class="btn-pill-toggle is-small vmba-restore" data-ba="restore">${orphan ? t('vmba.restore_new', 'Restore as new…') : t('vmba.restore', 'Restore…')}</button>
          ${menuHtml({ id: `vmba-menu-${b.id}`, label: DOTS, icon: true, aria: t('vmba.more', 'More for the backup of {when}', { when: when(b) }), items: [{ cmd: 'delete', label: t('vm.delete', 'Delete'), danger: true }] })}`
        : ''
    }
  </li>`;
}

function headLine(g) {
  if (!g.vm)
    return html`<span class="vmba-line" data-tone="plain"><i class="vmx-dot" aria-hidden="true"></i>${t('vmx.bk_deleted', 'Machine deleted')}</span>`;
  const badge = stateBadge(g.vm);
  const plan = planOf(g.id);
  const parts = [badge.text];
  if (plan) parts.push(scheduleWords(plan));
  else if (!isOff(g.vm) && g.id in bs.going) parts.push(t('vmba.keeps_running', 'keeps running while it is backed up'));
  const tested = plan?.last_test?.vm_id === g.id ? html`<span class="vmba-test">${testWords(plan)}</span>` : '';
  return html`<span class="vmba-line" data-tone="${badge.tone}"><i class="vmx-dot" aria-hidden="true"></i>${parts.join(' · ')}</span>${tested}`;
}

function goingHtml(g) {
  const pct = bs.going[g.id];
  const words = [t('vmx.bk_working', 'Backing up…')];
  if (typeof pct === 'number') words.push(`${Math.round(pct)}%`);
  return html`<div class="vmba-going" role="status">
    <progress class="vmba-bar" max="100" ${typeof pct === 'number' ? html`value="${pct}"` : ''} aria-label="${t('vmx.bk_working', 'Backing up…')}" data-i18n-aria-label="vmx.bk_working"></progress>
    <span>${words.join(' · ')}</span>
  </div>`;
}

function cardHtml(g, manage) {
  const all = bs.open.has(g.id);
  const shown = all ? g.backups : g.backups.slice(0, SHOWN);
  const more = g.backups.length - shown.length;
  const who = g.vm || { name: g.name };
  return html`<section class="vmba-card kb-box${g.vm ? '' : ' is-gone'}" data-group="${g.id}" aria-label="${g.name}">
    <div class="vmba-head">
      <span class="vmx-os vmba-os" data-hue="${g.vm ? osHue(who) : ''}" aria-hidden="true">${osLetter(who)}</span>
      <div class="vmba-title"><strong>${g.name}</strong>${headLine(g)}</div>
      ${g.id in bs.going ? goingHtml(g) : manage && g.vm ? html`<button type="button" class="btn-pill-toggle is-small" data-ba="now">${t('vbp.run', 'Back up now')}</button>` : ''}
    </div>
    <ul class="vmba-rows">${shown.map((b) => rowHtml(b, g, manage))}</ul>
    ${more > 0 ? html`<button type="button" class="vmx-link vmba-older" data-ba="older">${t('vmba.older', 'Older backups: {n}', { n: more })}</button>` : ''}
  </section>`;
}

/** The note under the title: backups outlive their machine, and which machines have none. */
function noteHtml(groups, manage) {
  const covered = new Set(groups.map((g) => g.id));
  for (const p of bs.plans) for (const m of p.machines || []) covered.add(String(m.id));
  const bare = (vmState.list || []).filter((v) => !covered.has(String(v.id)));
  const names = bare.map((v) => v.name).join(', ');
  return html`<p class="vmba-note">${INFO}<span>${t('vmba.outlive', 'Backups stay when a machine is deleted: restore one as a new machine.')}${
    bare.length ? ` ${t('vmba.none_yet', 'No backup yet: {names}.', { names })}` : ''
  }</span>${manage && bare.length ? html`<button type="button" class="vmx-link" data-ba="setup" data-vm="${bare[0].id}">${t('vmba.set_up', 'Set them up ›')}</button>` : ''}</p>`;
}

/** The side panel that restores one backup. */
export function panelHtml(b, g, how = 'new', name = '') {
  if (!b) return '';
  const orphan = !g?.vm;
  const running = !!g?.vm && !isOff(g.vm);
  const vmName = g?.name || b.vm_name || '';
  const pick = orphan || running ? 'new' : how;
  const tile = (label, value) => html`<div class="vmba-tile"><span>${label}</span><strong>${value}</strong></div>`;
  return html`<aside class="vmba-panel" aria-labelledby="vmba-panel-title">
    <div class="vmba-panel-head">
      <span class="vmx-os vmba-os" data-hue="${g?.vm ? osHue(g.vm) : ''}" aria-hidden="true">${osLetter(g?.vm || { name: vmName })}</span>
      <div><h4 id="vmba-panel-title">${t('vmba.restore_title', 'Restore {name}', { name: vmName })}</h4>
        <span class="vmx-muted">${t('vmba.from', 'From the backup of {when}', { when: when(b) })}</span></div>
      <button type="button" class="btn-pill-toggle is-ghost is-small vmba-x" data-ba="close" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn">×</button>
    </div>
    <div class="vmba-tiles">
      ${tile(t('vmba.size', 'Size'), sizeOf(b) || '—')}
      ${tile(t('vmba.made_by', 'Made by'), b.reason === 'on-demand' ? t('vmba.by_hand', 'Someone, by hand') : t('vmba.by_itself', 'Kiboto, on its schedule'))}
    </div>
    <fieldset class="vmba-how"><legend>${t('vmba.how', 'How')}</legend>
      ${
        orphan
          ? ''
          : html`<label class="vmba-choice${running ? ' is-off' : ''}"><input type="radio" name="vmba-how" value="back" ${pick === 'back' ? 'checked' : ''} ${running ? 'disabled' : ''} />
          <span><strong>${t('vmba.put_back', 'Put {name} back as it was then', { name: vmName })}</strong>
          <span class="vmx-muted">${running ? t('vmx.bk_shut_first', 'Shut {name} down first, or restore the backup as a new machine.', { name: vmName }) : t('vmba.put_back_d', 'It is off, so this can start now. What it holds today is replaced.')}</span></span></label>`
      }
      <label class="vmba-choice"><input type="radio" name="vmba-how" value="new" ${pick === 'new' ? 'checked' : ''} />
        <span><strong>${t('vmba.as_new', 'As a new machine')}</strong>
        <span class="vmx-muted">${t('vmba.as_new_d', 'The backup is copied into a new machine. {name} is not changed.', { name: vmName })}</span></span></label>
      <div class="vmba-name" ${pick === 'new' ? '' : 'hidden'}>
        <label class="vmx-label" for="vmba-new-name">${t('vmx.new_name', 'Name of the new machine')}</label>
        <input id="vmba-new-name" class="vmx-input" type="text" maxlength="64" value="${name || restoredAs(b)}" aria-describedby="vmba-name-rule" />
        ${nameRuleHtml('vmba-name-rule')}
      </div>
    </fieldset>
    <p class="vmba-need">${INFO}<span>${t('vmba.needs', 'Needs {size} of free space. A new machine stays off until you start it.', { size: sizeOf(b) || '—' })}</span></p>
    <div class="vmba-panel-foot">
      <button type="button" class="btn-pill-toggle is-small is-ghost" data-ba="close">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-primary" data-ba="go">${pick === 'new' ? t('vmx.bk_as_new', 'Restore as a new machine') : t('vmba.put_back_go', 'Put it back')}</button>
    </div>
  </aside>`;
}

/** The whole page. */
export function pageHtml(manage = mayManageVms()) {
  const groups = groupBackups(bs.backups);
  const total = bs.backups.reduce((n, b) => n + (Number(b.size_bytes) || 0), 0);
  const picked = bs.backups.find((b) => b.id === bs.panel) || null;
  const group = picked ? groups.find((g) => g.backups.includes(picked)) : null;
  return html`<div class="vmba-page${picked ? ' has-panel' : ''}">
    <div class="vmba-main">
      <div class="vmdi-top">
        <button type="button" class="btn-pill-toggle is-small vmset-back" data-ba="back" aria-label="${t('vmhs.back', 'Back to Machines')}" data-i18n-aria-label="vmhs.back" title="${t('vmhs.back', 'Back to Machines')}" data-i18n-title="vmhs.back">${BACK}</button>
        <div class="vmdi-title"><h3 id="vmba-title">${t('vmx.bk_all_title', 'Backups of all machines')}</h3>
          <p class="vmdi-sub">${t('vmba.sub', '{n} in all · {size}', { n: bs.backups.length, size: formatBytes(total) })}</p></div>
        <span class="vmx-top-gap"></span>
        ${manage ? html`<button type="button" class="btn-pill-toggle is-small" data-ba="times">${t('vmba.times', 'Backup times…')}</button>` : ''}
      </div>
      ${noteHtml(groups, manage)}
      ${!bs.loaded ? html`<p class="vmx-muted">${t('vsn.bk_loading', 'Loading backups…')}</p>` : groups.length ? groups.map((g) => cardHtml(g, manage)) : html`<p class="vmx-empty">${t('vmx.bk_none_all', 'No machine has a backup yet.')}</p>`}
    </div>
    ${picked ? panelHtml(picked, group, bs.how, bs.name) : ''}
  </div>`;
}

async function load() {
  const [backups, plans] = await Promise.all([
    api.get('/api/vms/backups').catch((err) => {
      showToast(
        t('vsn.bk_failed', 'Could not load the backups: {error}', { error: err.message || err.detail }),
        'error'
      );
      return null;
    }),
    api.get('/api/vms/backup-plans').catch(() => null),
  ]);
  if (backups) bs.backups = backupList(backups);
  bs.plans = Array.isArray(plans?.plans) ? plans.plans : [];
  if (bs.panel && !bs.backups.some((b) => b.id === bs.panel)) bs.panel = '';
  bs.loaded = true;
}

function draw() {
  const el = root();
  if (!el || el.hidden) return;
  el.innerHTML = String(pageHtml());
  el.querySelectorAll('.vmba-row .vmx-menu-wrap').forEach((w) => {
    const id = /** @type {HTMLElement | null} */ (w.closest('[data-bk]'))?.dataset.bk || '';
    bindMenu(/** @type {HTMLElement} */ (w), () => removeBackup(id));
  });
}

function removeBackup(id) {
  showConfirmToast(t('vsn.del_bk_q', 'Delete the backup “{id}”? This can’t be undone.', { id }), async () => {
    try {
      await api.delete(`/api/vms/backups/${encodeURIComponent(id)}`, { confirmed: true });
      showToast(t('toast.deleted_backup', "Deleted backup '{bId}'.", { bId: id }), 'success');
      await load();
      draw();
    } catch (err) {
      showToast(t('toast.delete_failed', 'Delete failed: {error}', { error: err.message || err.detail }), 'error');
    }
  });
}

/** Back up now: a job whose percent shows on the card; a running machine keeps running. */
async function backUpNow(vmId) {
  const vm = (vmState.list || []).find((v) => String(v.id) === vmId);
  if (!vm) return;
  bs.going[vmId] = null;
  draw();
  try {
    const res = await api.post(`/api/vms/${encodeURIComponent(vmId)}/backup`, { reason: 'on-demand' });
    const jobId = res?.job_id || res?.job?.id;
    const end = jobId
      ? await followVmJob(jobId, (job) => {
          bs.going[vmId] = typeof job?.percent === 'number' ? job.percent : null;
          draw();
        })
      : { status: 'done', error: '' };
    if (end.status === 'error') throw new Error(end.error || t('vmx.err_generic', 'It stopped with an error.'));
    showToast(t('toast.hyper_backup_created_for_vm', "Backup of VM '{name}' saved.", { name: vm.name }), 'success');
  } catch (err) {
    showToast(
      t('toast.failed_creating_hyper_backup', 'Backup failed: {error}', { error: err.message || err.detail }),
      'error'
    );
  }
  delete bs.going[vmId];
  await load();
  draw();
}

/** Restores the backup in the panel, the way it says. */
async function restore(el) {
  const b = bs.backups.find((x) => x.id === bs.panel);
  if (!b) return;
  const go = /** @type {HTMLButtonElement} */ (el.querySelector('[data-ba="go"]'));
  const asNew = bs.how === 'new' || !el.querySelector('input[name="vmba-how"][value="back"]:not(:disabled)');
  const input = /** @type {HTMLInputElement | null} */ (el.querySelector('#vmba-new-name'));
  if (asNew && input && !nameFieldOk(input, el.querySelector('#vmba-name-rule'))) return;
  const name = input?.value.trim() || '';
  const run = async () => {
    go.disabled = true;
    try {
      const res = await api.post(
        `/api/vms/backups/${encodeURIComponent(b.id)}/restore`,
        asNew ? { as_new: true, name } : {},
        { confirmed: true }
      );
      const jobId = res?.job_id || res?.job?.id;
      const end = jobId ? await followVmJob(jobId) : { status: 'done', error: '' };
      if (end.status === 'error') throw new Error(end.error || t('vmx.err_generic', 'It stopped with an error.'));
      showToast(
        asNew
          ? t('vmx.bk_restored_new', '{name} was restored as a new machine.', { name })
          : t('vmx.bk_restored', 'The backup was restored.'),
        'success'
      );
      bs.panel = '';
      vmState.reload?.();
      await load();
      draw();
    } catch (err) {
      go.disabled = false;
      showToast(t('toast.restore_failed', 'Restore failed: {error}', { error: err.message || err.detail }), 'error');
    }
  };
  if (asNew) return run();
  showDangerConfirm(
    t('vsn.restore_q', 'Restore {name} from the backup “{id}”? Its disks and settings are replaced by the backup’s.', {
      name: b.vm_name || '',
      id: b.id,
    }),
    run
  );
}

function openPanel(id) {
  bs.panel = id;
  bs.how = 'new';
  bs.name = '';
  draw();
  /** @type {HTMLElement | null} */ (root()?.querySelector('.vmba-panel input[name="vmba-how"]:checked'))?.focus();
}

function onClick(el, e) {
  const btn = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-ba]'));
  const what = btn?.dataset.ba || '';
  const group = /** @type {HTMLElement | null} */ (btn?.closest('[data-group]'))?.dataset.group || '';
  if (what === 'back') return closeAllBackups();
  if (what === 'times') return void import('./settings-page.js').then((m) => m.openVmSettings());
  if (what === 'setup') {
    closeAllBackups();
    return void openMachinePage(btn?.dataset.vm || '', 'backups');
  }
  if (what === 'older') {
    bs.open.add(group);
    return draw();
  }
  if (what === 'now') return void backUpNow(group);
  if (what === 'restore')
    return openPanel(/** @type {HTMLElement | null} */ (btn?.closest('[data-bk]'))?.dataset.bk || '');
  if (what === 'close') {
    bs.panel = '';
    return draw();
  }
  if (what === 'go') return void restore(el);
}

function bind(el) {
  if (el.dataset.bound) return;
  el.dataset.bound = '1';
  el.addEventListener('click', (e) => onClick(el, e));
  el.addEventListener('change', (e) => {
    const input = /** @type {HTMLInputElement} */ (e.target);
    if (input.name !== 'vmba-how') return;
    bs.how = input.value;
    bs.name = /** @type {HTMLInputElement | null} */ (el.querySelector('#vmba-new-name'))?.value || bs.name;
    draw();
    /** @type {HTMLElement | null} */ (el.querySelector(`input[name="vmba-how"][value="${bs.how}"]`))?.focus();
  });
  el.addEventListener('input', (e) => {
    const input = /** @type {HTMLInputElement} */ (e.target);
    if (input.id === 'vmba-new-name') bs.name = input.value;
  });
  el.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && bs.panel) {
      bs.panel = '';
      draw();
    }
  });
}

/** Opens Backups of all machines in the VM window. */
export async function openAllBackups() {
  const win = document.getElementById('vm-manager-window');
  if (win && win.style.display === 'none') /** @type {any} */ (window).openVmManager?.();
  const el = root();
  if (!el) return null;
  closeMachinePage();
  hideOtherPages('vm-backups');
  bs.panel = '';
  bs.open = new Set();
  el.hidden = false;
  setLibraryHidden(true);
  bind(el);
  draw();
  /** @type {HTMLElement | null} */ (el.querySelector('[data-ba="back"]'))?.focus();
  await load();
  draw();
  if (
    document.body?.classList.contains('phone-shell') &&
    !el.hidden &&
    win &&
    !win.hidden &&
    !win.classList.contains('window-minimized') &&
    win.style.display !== 'none'
  ) {
    /** @type {any} */ (window).kibotoPhoneShell?.setHeader?.({
      pageId: 'vm-manager-window',
      title: t('vmx.bk_all_title', 'Backups of all machines'),
      backLabel: t('vmcv.title', 'Machines'),
      onBack: () => closeAllBackups(),
    });
  }
  /** @type {HTMLElement | null} */ (el.querySelector('[data-ba="back"]'))?.focus();
  return el;
}

/** Back to the machines. */
export function closeAllBackups() {
  const el = root();
  if (el) {
    el.hidden = true;
    el.innerHTML = '';
  }
  setLibraryHidden(false);
  if (document.body?.classList.contains('phone-shell')) {
    /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.('vm-manager-window');
  }
  /** @type {HTMLElement | null} */ (document.getElementById('btn-vm-backups'))?.focus();
}

/** For tests: the page's state back to empty. */
export function resetAllBackups() {
  Object.assign(bs, {
    backups: [],
    plans: [],
    open: new Set(),
    panel: '',
    how: 'new',
    name: '',
    going: {},
    loaded: false,
  });
}
