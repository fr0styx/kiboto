/**
 * Make a copy of a machine and export it (VM rebuild). A copy is full (its own disks) or linked
 * (small, shares the original's disk as it is now); an export is an OVA for VMware and VirtualBox or
 * a plain qcow2 disk, written by a job into the installer folder.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { vmState } from './state.js';
import { openVmDialog } from './dialog.js';
import { followVmJob, progressHtml, showProgress } from './jobs.js';
import { nameFieldOk, nameRuleHtml } from './words.js';

/** A free name for a copy: "name-copy", "name-copy-2", … */
export function copyName(base, vms = vmState.list) {
  const stem = String(base || 'vm').slice(0, 56);
  const taken = new Set((vms || []).map((v) => v.name));
  let name = `${stem}-copy`;
  for (let i = 2; taken.has(name); i += 1) name = `${stem}-copy-${i}`;
  return name;
}

async function finish(res, modal, words) {
  const jobId = res?.job_id || res?.job?.id;
  if (!jobId) return { status: 'done', error: '' };
  return followVmJob(jobId, (job) => showProgress(modal, job, words));
}

/** The "Make a copy" dialog. */
export function openCloneDialog(vm) {
  const { modal, close } = openVmDialog({
    id: 'modal-vm-clone',
    title: t('vmx.clone_title', 'Make a copy of {name}', { name: vm.name }),
    body: html`<label class="vmx-label" for="vmx-clone-name">${t('vmx.new_name', 'Name of the new machine')}</label>
      <input id="vmx-clone-name" class="vmx-input" type="text" maxlength="64" value="${copyName(vm.name)}" aria-describedby="vmx-clone-name-rule" />
      ${nameRuleHtml('vmx-clone-name-rule')}
      <fieldset class="vmx-choices">
        <legend>${t('vmx.clone_kind', 'What kind of copy')}</legend>
        <label class="vmx-radio"><input type="radio" name="vmx-clone-kind" value="full" checked />
          <span><strong>${t('vmx.clone_full', 'A full copy')}</strong>
          <span class="vmx-hint">${t('vmx.clone_full_hint', 'Its own disks, as big as the original’s. Takes a while.')}</span></span></label>
        <label class="vmx-radio"><input type="radio" name="vmx-clone-kind" value="linked" />
          <span><strong>${t('vmx.clone_linked', 'A linked copy')}</strong>
          <span class="vmx-hint">${t('vmx.clone_linked_hint', 'Ready at once and small: it keeps only its own changes. The original’s disk must stay.')}</span></span></label>
      </fieldset>
      ${progressHtml()}`,
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-x="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-x="go">${t('vmx.clone_go', 'Make the copy')}</button>`,
  });
  modal.querySelector('[data-x="cancel"]')?.addEventListener('click', close);
  const go = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-x="go"]'));
  go.addEventListener('click', async () => {
    const input = /** @type {HTMLInputElement} */ (modal.querySelector('#vmx-clone-name'));
    const name = input.value.trim();
    if (!nameFieldOk(input, modal.querySelector('#vmx-clone-name-rule'))) return;
    const linked =
      /** @type {HTMLInputElement | null} */ (modal.querySelector('input[name="vmx-clone-kind"]:checked'))?.value ===
      'linked';
    go.disabled = true;
    try {
      const res = await api.post(`/api/vms/${encodeURIComponent(vm.id)}/clone`, { name, linked });
      const end = await finish(res, modal, t('vmx.clone_working', 'Copying the disks…'));
      if (end.status === 'error') throw new Error(end.error || t('vmx.err_generic', 'It stopped with an error.'));
      showToast(t('vmx.clone_done', '{name} is ready.', { name }), 'success');
      close();
      vmState.reload?.();
    } catch (err) {
      go.disabled = false;
      showToast(t('vmx.clone_failed', 'The copy was not made: {error}', { error: err.message || err.detail }), 'error');
    }
  });
  return modal;
}

/** The "Export" dialog. */
export function openExportDialog(vm) {
  const { modal, close } = openVmDialog({
    id: 'modal-vm-export',
    title: t('vmx.export_title', 'Export {name}', { name: vm.name }),
    body: html`<fieldset class="vmx-choices">
        <legend>${t('vmx.export_kind', 'As what')}</legend>
        <label class="vmx-radio"><input type="radio" name="vmx-export-format" value="ova" checked />
          <span><strong>${t('vmx.export_ova', 'OVA file')}</strong>
          <span class="vmx-hint">${t('vmx.export_ova_hint', 'Opens in VMware, VirtualBox and Proxmox, with its settings.')}</span></span></label>
        <label class="vmx-radio"><input type="radio" name="vmx-export-format" value="qcow2" />
          <span><strong>${t('vmx.export_disk', 'Disk only (qcow2)')}</strong>
          <span class="vmx-hint">${t('vmx.export_disk_hint', 'Its system disk, for another Kiboto or any QEMU host.')}</span></span></label>
      </fieldset>
      <p class="vmx-hint">${t('vmx.export_where', 'The file is saved in the installer folder, where Import and other machines find it.')}</p>
      ${progressHtml()}`,
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-x="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-x="go">${t('vmx.export_go', 'Export')}</button>`,
  });
  modal.querySelector('[data-x="cancel"]')?.addEventListener('click', close);
  const go = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-x="go"]'));
  go.addEventListener('click', async () => {
    const format =
      /** @type {HTMLInputElement | null} */ (modal.querySelector('input[name="vmx-export-format"]:checked'))?.value ||
      'ova';
    go.disabled = true;
    try {
      const res = await api.post(`/api/vms/${encodeURIComponent(vm.id)}/export`, { format });
      const end = await finish(res, modal, t('vmx.export_working', 'Writing the file…'));
      if (end.status === 'error') throw new Error(end.error || t('vmx.err_generic', 'It stopped with an error.'));
      showToast(t('vmx.export_done', '{name} was exported.', { name: vm.name }), 'success');
      close();
    } catch (err) {
      go.disabled = false;
      showToast(
        t('vmx.export_failed', 'The export did not finish: {error}', { error: err.message || err.detail }),
        'error'
      );
    }
  });
  return modal;
}
