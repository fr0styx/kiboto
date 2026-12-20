/**
 * Machine templates (vm_templates on the server): "Make this a template…" in a stopped machine's
 * "⋯" menu, and "New machine from this template…" on a template. Making one asks first; the safer
 * choice, picked at first, makes a template copy and keeps the machine as it is. A template can't
 * be started; a new machine from it is a linked clone (the default) or a full copy, with its own
 * name and network address, and its own identity inside where Kiboto can give one (cloud-init).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { vmState } from './state.js';
import { openVmDialog } from './dialog.js';
import { followVmJob, progressHtml, showProgress } from './jobs.js';
import { isWindows, nameFieldOk, nameRuleHtml, refusalText } from './words.js';

/** A free name: `stem`, else "stem 2", "stem 3", … */
export function freeName(stem, vms = vmState.list) {
  const base = String(stem || 'vm').slice(0, 60);
  const taken = new Set((vms || []).map((v) => String(v.name).toLowerCase()));
  let name = base;
  for (let i = 2; taken.has(name.toLowerCase()); i += 1) name = `${base} ${i}`;
  return name;
}

/** The machine was made from a cloud image with Kiboto's cloud-init disc. */
const cloudInit = (vm) => !isWindows(vm) && (!!vm?.cloud_init_user || vm?.preset === 'cloud');

/** What happens to the identity inside the machines made from it, in one sentence. */
export function identityWords(vm, making = false) {
  if (isWindows(vm))
    return making
      ? t(
          'vmtpl.sysprep',
          'Windows: run sysprep in it first (Generalize, then Shut down), so each machine made from it gets its own identity.'
        )
      : t('vmtpl.sysprep_new', 'Windows gets its own identity only if the template was prepared with sysprep.');
  if (cloudInit(vm))
    return t(
      'vmtpl.fresh_cloud',
      'Each new machine gets its own cloud-init identity at its first start: its name as host name, new SSH host keys and an address from DHCP.'
    );
  return t(
    'vmtpl.fresh_none',
    'Inside, a new machine keeps the identity the template has, such as its host name and SSH host keys.'
  );
}

async function finish(res, modal, words) {
  const jobId = res?.job_id;
  if (!jobId) return { status: 'done', error: '' };
  return followVmJob(jobId, (job) => showProgress(modal, job, words));
}

const picked = (modal, name) =>
  /** @type {HTMLInputElement | null} */ (modal.querySelector(`input[name="${name}"]:checked`))?.value || '';

/** "Make this a template…": asks first; the template copy (the machine stays) is picked. */
export function openMakeTemplateDialog(vm) {
  const { modal, close } = openVmDialog({
    id: 'modal-vm-template',
    title: t('vmtpl.make_title', 'Make {name} a template', { name: vm.name }),
    body: html`<p class="vmx-hint">${t('vmtpl.what', 'A template can’t be started. You make new machines from it, as linked or full copies.')}</p>
      <fieldset class="vmx-choices">
        <legend>${t('vmtpl.how', 'How')}</legend>
        <label class="vmx-radio"><input type="radio" name="vmx-tpl-kind" value="copy" checked />
          <span><strong>${t('vmtpl.copy', 'Make a template copy')}</strong>
          <span class="vmx-hint">${t('vmtpl.copy_hint', '{name} stays as it is. The template is a full copy of it. Takes a while.', { name: vm.name })}</span></span></label>
        <label class="vmx-radio"><input type="radio" name="vmx-tpl-kind" value="convert" />
          <span><strong>${t('vmtpl.convert', 'Turn {name} itself into a template', { name: vm.name })}</strong>
          <span class="vmx-hint">${t('vmtpl.convert_hint', 'Nothing is copied. It can’t be started any more.')}</span></span></label>
      </fieldset>
      <div class="vmx-tpl-name">
        <label class="vmx-label" for="vmx-tpl-name">${t('vmtpl.name', 'Name of the template')}</label>
        <input id="vmx-tpl-name" class="vmx-input" type="text" maxlength="64" value="${freeName(`${vm.name} template`)}" aria-describedby="vmx-tpl-name-rule" />
        ${nameRuleHtml('vmx-tpl-name-rule')}
      </div>
      <p class="vmx-note" role="note">${identityWords(vm, true)}</p>
      ${progressHtml()}`,
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-x="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-x="go">${t('vmtpl.make_go', 'Make the template')}</button>`,
  });
  modal.querySelector('[data-x="cancel"]')?.addEventListener('click', close);
  const nameBox = /** @type {HTMLElement} */ (modal.querySelector('.vmx-tpl-name'));
  modal.querySelectorAll('input[name="vmx-tpl-kind"]').forEach((r) =>
    r.addEventListener('change', () => {
      nameBox.hidden = picked(modal, 'vmx-tpl-kind') !== 'copy';
    })
  );
  const go = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-x="go"]'));
  go.addEventListener('click', async () => {
    const keep = picked(modal, 'vmx-tpl-kind') !== 'convert';
    const input = /** @type {HTMLInputElement} */ (modal.querySelector('#vmx-tpl-name'));
    if (keep && !nameFieldOk(input, modal.querySelector('#vmx-tpl-name-rule'))) return;
    const name = keep ? input.value.trim() : vm.name;
    go.disabled = true;
    try {
      const res = await api.post(`/api/vms/${encodeURIComponent(vm.id)}/template`, {
        keep_original: keep,
        ...(keep ? { name } : {}),
      });
      const end = await finish(res, modal, t('vmx.clone_working', 'Copying the disks…'));
      if (end.status === 'error') throw new Error(end.error || t('vmx.err_generic', 'It stopped with an error.'));
      showToast(t('vmtpl.made', '{name} is a template now.', { name }), 'success');
      close();
      vmState.reload?.();
    } catch (err) {
      go.disabled = false;
      showToast(t('vmtpl.make_failed', 'The template was not made: {error}', { error: refusalText(err) }), 'error');
    }
  });
  return modal;
}

/** "New machine from this template…": a linked clone (picked) or a full copy. */
export function openFromTemplateDialog(vm) {
  const stem = String(vm.name || '').replace(/\s*template$/i, '') || String(vm.name || 'vm');
  const { modal, close } = openVmDialog({
    id: 'modal-vm-from-template',
    title: t('vmtpl.from_title', 'New machine from {name}', { name: vm.name }),
    body: html`<label class="vmx-label" for="vmx-from-name">${t('vmx.new_name', 'Name of the new machine')}</label>
      <input id="vmx-from-name" class="vmx-input" type="text" maxlength="64" value="${freeName(`${stem} 1`)}" aria-describedby="vmx-from-name-rule" />
      ${nameRuleHtml('vmx-from-name-rule')}
      <fieldset class="vmx-choices">
        <legend>${t('vmx.clone_kind', 'What kind of copy')}</legend>
        <label class="vmx-radio"><input type="radio" name="vmx-from-kind" value="linked" checked />
          <span><strong>${t('vmtpl.linked', 'A linked clone')}</strong>
          <span class="vmx-hint">${t('vmtpl.linked_hint', 'Ready at once and small: it keeps only its own changes. The template stays while it is there.')}</span></span></label>
        <label class="vmx-radio"><input type="radio" name="vmx-from-kind" value="full" />
          <span><strong>${t('vmx.clone_full', 'A full copy')}</strong>
          <span class="vmx-hint">${t('vmtpl.full_hint', 'Its own disks, as big as the template’s. Takes a while.')}</span></span></label>
      </fieldset>
      <p class="vmx-note" role="note">${t('vmtpl.fresh_mac', 'It gets its own network address.')} ${identityWords(vm)}</p>
      ${progressHtml()}`,
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-x="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-x="go">${t('vmtpl.from_go', 'Make the machine')}</button>`,
  });
  modal.querySelector('[data-x="cancel"]')?.addEventListener('click', close);
  const go = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-x="go"]'));
  go.addEventListener('click', async () => {
    const input = /** @type {HTMLInputElement} */ (modal.querySelector('#vmx-from-name'));
    if (!nameFieldOk(input, modal.querySelector('#vmx-from-name-rule'))) return;
    const name = input.value.trim();
    const linked = picked(modal, 'vmx-from-kind') !== 'full';
    go.disabled = true;
    try {
      const res = await api.post(`/api/vms/${encodeURIComponent(vm.id)}/clone`, { name, linked });
      const end = await finish(res, modal, t('vmx.clone_working', 'Copying the disks…'));
      if (end.status === 'error') throw new Error(end.error || t('vmx.err_generic', 'It stopped with an error.'));
      showToast(t('vmx.clone_done', '{name} is ready.', { name }), 'success');
      if (res?.warning)
        showToast(
          t('vmtpl.seed_failed', 'Its new cloud-init disc was not made, so it starts set up as the template is.'),
          'warning'
        );
      close();
      vmState.reload?.();
    } catch (err) {
      go.disabled = false;
      showToast(t('vmtpl.from_failed', 'The machine was not made: {error}', { error: refusalText(err) }), 'error');
    }
  });
  return modal;
}
