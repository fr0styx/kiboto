/**
 * VM backups (VM rebuild): "Back up now" runs as a job with a progress bar, and a running machine
 * keeps running (the server backs up a snapshot); every backup can be restored as a new machine;
 * and one list shows the backups of all machines, those of deleted machines too, which could not be
 * reached before.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast, showConfirmToast, showDangerConfirm } from '../../toast.js';
import { vmState } from './state.js';
import { openVmDialog } from './dialog.js';
import { followVmJob, progressHtml, showProgress } from './jobs.js';
import { nameOk } from './words.js';
import { isOff } from './power.js';
import { mountPlanCard } from './backup-plans.js';
import { mayManageVms } from './rights.js';

/** The backups list from either answer shape. */
export const backupList = (data) => (Array.isArray(data) ? data : data?.backups || []);

/** True when the machine a backup belongs to no longer exists. */
export function isOrphan(b, vms = vmState.list) {
  if (b?.vm_exists === false) return true;
  if (b?.vm_exists === true) return false;
  return !!b?.vm_id && !(vms || []).some((v) => v.id === b.vm_id);
}

/** A free name for a machine restored as new. */
export function restoredName(base, vms = vmState.list) {
  const stem =
    String(base || 'vm')
      .replace(/[^a-zA-Z0-9_-]/g, '-')
      .slice(0, 50) || 'vm';
  const taken = new Set((vms || []).map((v) => v.name));
  let name = `${stem}-restored`;
  for (let i = 2; taken.has(name); i += 1) name = `${stem}-restored-${i}`;
  return name;
}

function rowHtml(b, showVm, manage = true) {
  const orphan = isOrphan(b);
  return html`<li class="vmx-bk" data-bk="${b.id}" data-vm="${b.vm_id || ''}">
    <div class="vmx-bk-main">
      ${
        showVm
          ? html`<strong>${b.vm_name || b.vm_id || t('vmm.appliance', 'Virtual machine')}</strong>
            ${orphan ? html`<span class="kb-tag kb-tag--plain">${t('vmx.bk_deleted', 'Machine deleted')}</span>` : ''}`
          : ''
      }
      <span class="vmx-bk-when">${b.created_at_iso || b.created_at || '—'}</span>
      <span class="vmx-muted">${b.size_formatted || ''}</span>
    </div>
    ${manage ? rowActs(orphan) : ''}
  </li>`;
}

/** A row's buttons: restore and delete (vms:manage, as the routes check). */
function rowActs(orphan) {
  return html`<div class="vmx-bk-acts">
      <button type="button" class="btn-pill-toggle is-small" data-bk-act="new">${t('vmx.bk_as_new', 'Restore as a new machine')}</button>
      ${orphan ? '' : html`<button type="button" class="btn-pill-toggle is-small" data-bk-act="replace">${t('vsn.restore', 'Restore')}</button>`}
      <button type="button" class="btn-pill-toggle is-small is-danger" data-bk-act="delete">${t('vm.delete', 'Delete')}</button>
    </div>`;
}

/** The list's markup. */
export function backupsHtml(backups, showVm = false, manage = true) {
  if (!backups.length) {
    return html`<p class="vmx-empty">${
      showVm
        ? t('vmx.bk_none_all', 'No machine has a backup yet.')
        : t('vsn.no_backups', 'No backups of this VM yet. “Back up now” saves its settings and disks in one archive.')
    }</p>`;
  }
  return html`<ul class="vmx-bk-list">${backups.map((b) => rowHtml(b, showVm, manage))}</ul>`;
}

async function runMaybeJob(res, root, words) {
  const jobId = res?.job_id || res?.job?.id;
  if (!jobId) return { status: 'done', error: '' };
  return followVmJob(jobId, (job) => showProgress(root, job, words));
}

/** Restore a backup as a new machine: asks for the name, then runs it (as a job when it is one). */
export function restoreAsNew(b, after = () => {}) {
  const suggested = restoredName(b.vm_name || b.vm_id);
  const { modal, close } = openVmDialog({
    id: 'modal-vm-restore-new',
    title: t('vmx.bk_as_new', 'Restore as a new machine'),
    body: html`<label class="vmx-label" for="vmx-restore-name">${t('vmx.new_name', 'Name of the new machine')}</label>
      <input id="vmx-restore-name" class="vmx-input" type="text" maxlength="64" value="${suggested}" />
      <p class="vmx-hint">${t('vmd.name_rule', '2 to 64 characters. Spaces are fine; / \\ < > " and ` are not.')}</p>
      <p class="vmx-hint">${t('vmx.bk_new_hint', 'The backup is copied into a new machine. The original machine, if it still exists, is not changed.')}</p>
      ${progressHtml()}`,
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-x="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-x="go">${t('vmx.bk_restore_go', 'Restore')}</button>`,
  });
  modal.querySelector('[data-x="cancel"]')?.addEventListener('click', close);
  const go = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-x="go"]'));
  go?.addEventListener('click', async () => {
    const input = /** @type {HTMLInputElement} */ (modal.querySelector('#vmx-restore-name'));
    const name = input.value.trim();
    if (!nameOk(name)) {
      input.setAttribute('aria-invalid', 'true');
      input.focus();
      return;
    }
    go.disabled = true;
    try {
      const res = await api.post(
        `/api/vms/backups/${encodeURIComponent(b.id)}/restore`,
        { as_new: true, name },
        { confirmed: true }
      );
      const end = await runMaybeJob(res, modal, t('vmx.bk_restoring', 'Restoring…'));
      if (end.status === 'error') throw new Error(end.error || t('vmx.err_generic', 'It stopped with an error.'));
      showToast(t('vmx.bk_restored_new', '{name} was restored as a new machine.', { name }), 'success');
      close();
      after();
    } catch (err) {
      go.disabled = false;
      showToast(t('toast.restore_failed', 'Restore failed: {error}', { error: err.message || err.detail }), 'error');
    }
  });
}

function bindRows(container, reload, ownVm = null) {
  container.querySelectorAll('[data-bk-act]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const row = /** @type {HTMLElement} */ (btn.closest('[data-bk]'));
      const id = row?.dataset.bk || '';
      const b = container._backups?.find((x) => x.id === id) || { id };
      const act = /** @type {HTMLElement} */ (btn).dataset.bkAct;
      if (act === 'new') return restoreAsNew(b, reload);
      if (act === 'replace') {
        const vm = vmState.list.find((v) => v.id === b.vm_id) || ownVm;
        if (vm && !isOff(vm)) {
          showToast(
            t('vmx.bk_shut_first', 'Shut {name} down first, or restore the backup as a new machine.', {
              name: vm.name,
            }),
            'warning'
          );
          return;
        }
        return showDangerConfirm(
          t(
            'vsn.restore_q',
            'Restore {name} from the backup “{id}”? Its disks and settings are replaced by the backup’s.',
            {
              name: vm?.name || b.vm_name || '',
              id,
            }
          ),
          async () => {
            try {
              await api.post(`/api/vms/backups/${encodeURIComponent(id)}/restore`, {}, { confirmed: true });
              showToast(t('vmx.bk_restored', 'The backup was restored.'), 'success');
              reload();
            } catch (err) {
              showToast(
                t('toast.restore_failed', 'Restore failed: {error}', { error: err.message || err.detail }),
                'error'
              );
            }
          }
        );
      }
      return showConfirmToast(
        t('vsn.del_bk_q', 'Delete the backup “{id}”? This can’t be undone.', { id }),
        async () => {
          try {
            await api.delete(`/api/vms/backups/${encodeURIComponent(id)}`, { confirmed: true });
            showToast(t('toast.deleted_backup', "Deleted backup '{bId}'.", { bId: id }), 'success');
            reload();
          } catch (err) {
            showToast(
              t('toast.delete_failed', 'Delete failed: {error}', { error: err.message || err.detail }),
              'error'
            );
          }
        }
      );
    });
  });
}

/**
 * The backups of one machine, with "Back up now" and its progress, inside `root`.
 * @param {HTMLElement} root
 * @param {any} vm
 */
export async function mountVmBackups(root, vm) {
  const running = !isOff(vm);
  root.innerHTML = html`<section class="vmx-plans" data-vm-plans></section>
    <div class="vmx-bk-head">
      <p class="vmx-hint">${
        running
          ? t(
              'vmx.bk_running',
              '{name} keeps running while it is backed up: Kiboto backs up a snapshot of its disks.',
              { name: vm.name }
            )
          : t('vsn.bk_desc', 'Archives (.tar.gz) that hold the VM’s settings and its disks.')
      }</p>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-bk-now>${t('ui.create_hyper_backup', 'Back up now')}</button>
    </div>
    ${progressHtml()}
    <div class="vmx-bk-body"><p class="vmx-muted">${t('vsn.bk_loading', 'Loading backups…')}</p></div>
    <button type="button" class="btn-pill-toggle is-ghost is-small" data-bk-all>${t('vmx.bk_all', 'Backups of all machines…')}</button>`;
  const body = /** @type {HTMLElement & {_backups?: any[]}} */ (root.querySelector('.vmx-bk-body'));
  const reload = async () => {
    try {
      const list = backupList(await api.get(`/api/vms/${encodeURIComponent(vm.id)}/backups`));
      body._backups = list;
      body.innerHTML = String(backupsHtml(list));
      bindRows(body, reload, vm);
    } catch (err) {
      body.textContent = t('vsn.bk_failed', 'Could not load the backups: {error}', {
        error: err.message || err.detail,
      });
    }
  };
  root.querySelector('[data-bk-all]')?.addEventListener('click', () => openAllBackups());
  const now = /** @type {HTMLButtonElement} */ (root.querySelector('[data-bk-now]'));
  now?.addEventListener('click', async () => {
    now.disabled = true;
    showProgress(root, { percent: null }, t('vmx.bk_starting', 'Starting the backup…'));
    try {
      const res = await api.post(`/api/vms/${encodeURIComponent(vm.id)}/backup`, { reason: 'on-demand' });
      const end = await runMaybeJob(res, root, t('vmx.bk_working', 'Backing up…'));
      if (end.status === 'error') throw new Error(end.error || t('vmx.err_generic', 'It stopped with an error.'));
      showToast(t('toast.hyper_backup_created_for_vm', "Backup of VM '{name}' saved.", { name: vm.name }), 'success');
      reload();
    } catch (err) {
      showToast(
        t('toast.failed_creating_hyper_backup', 'Backup failed: {error}', { error: err.message || err.detail }),
        'error'
      );
    } finally {
      now.disabled = false;
      const box = /** @type {HTMLElement | null} */ (root.querySelector('.vmx-progress'));
      if (box) box.hidden = true;
    }
  });
  const listed = reload(); // the list is asked for first, the plans beside it
  const plansBox = /** @type {HTMLElement | null} */ (root.querySelector('[data-vm-plans]'));
  if (plansBox) mountPlanCard(plansBox, vm); // scheduled backups (ADR 0015)
  await listed;
}

/** One list with the backups of every machine, deleted machines included. */
export async function openAllBackups() {
  const { modal } = openVmDialog({
    id: 'modal-vm-all-backups',
    title: t('vmx.bk_all_title', 'Backups of all machines'),
    body: html`<p class="vmx-hint">${t('vmx.bk_all_hint', 'Backups stay when a machine is deleted. Restore one as a new machine to bring it back.')}</p>
      <div class="vmx-bk-body"><p class="vmx-muted">${t('vsn.bk_loading', 'Loading backups…')}</p></div>`,
    wide: true,
  });
  const body = /** @type {HTMLElement & {_backups?: any[]}} */ (modal.querySelector('.vmx-bk-body'));
  const reload = async () => {
    try {
      const list = backupList(await api.get('/api/vms/backups'));
      body._backups = list;
      body.innerHTML = String(backupsHtml(list, true, mayManageVms())); // an account that may only look reads the list
      bindRows(body, () => {
        reload();
        vmState.reload?.();
      });
    } catch (err) {
      body.textContent = t('vsn.bk_failed', 'Could not load the backups: {error}', {
        error: err.message || err.detail,
      });
    }
  };
  await reload();
  return modal;
}
