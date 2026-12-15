/**
 * "Why it stopped" (VM rebuild): the error a machine stopped with, in words, and the last lines of
 * its log, linked from the card and from the dialog a failed start opens. The server kept both
 * (last_error, /error) but nothing showed them.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { vmState } from './state.js';
import { openVmDialog } from './dialog.js';
import { lastError } from './words.js';

/** What the dialog shows: the words and the log tail, from the list or from GET /{id}/error. */
export async function whyStoppedFacts(vmId) {
  const vm = vmState.list.find((v) => v.id === vmId) || { id: vmId };
  let err = lastError(vm);
  if (!err || !err.log_tail) {
    try {
      const res = await api.get(`/api/vms/${encodeURIComponent(vmId)}/error`);
      const fromServer = lastError({ last_error: res?.last_error });
      if (fromServer) {
        err = {
          text: err?.text || fromServer.text,
          log_tail: err?.log_tail || fromServer.log_tail || (typeof res?.last_error === 'string' ? res.last_error : ''),
        };
      }
    } catch {
      // the list's own words are enough to show
    }
  }
  return { vm, err };
}

/**
 * Opens the dialog.
 * @param {string} vmId
 * @param {{ onEdit?: () => void, onStart?: () => void, onChecks?: () => void }} [actions]
 */
export async function openWhyStopped(vmId, actions = {}) {
  const { vm, err } = await whyStoppedFacts(vmId);
  const name = vm.name || t('vmm.appliance', 'Virtual machine');
  const log = err?.log_tail || '';
  const body = html`<p class="vmx-why-text">${err?.text || t('vmx.why_none', 'Kiboto kept no error for this machine. It was shut down normally.')}</p>
    ${
      log
        ? html`<p class="vmx-why-label">${t('vmx.why_log', 'The last lines of its log:')}</p>
          <pre class="vmx-log" tabindex="0">${log}</pre>`
        : ''
    }
    <p class="vmx-why-tips">${t('vmx.why_tips', 'Often it is a disk or installer file that was moved, a USB device another machine uses, or too little free memory.')}</p>`;
  const footer = html`${log ? html`<button type="button" class="btn-pill-toggle is-small" data-why="copy">${t('vmx.why_copy', 'Copy the log')}</button>` : ''}
    <button type="button" class="btn-pill-toggle is-small" data-why="checks">${t('vmd.run_diag', 'Run KVM checks')}</button>
    <button type="button" class="btn-pill-toggle is-small" data-why="edit">${t('vmx.m_edit', 'Settings')}</button>
    ${vm.state !== 'running' ? html`<button type="button" class="btn-pill-toggle is-small is-primary" data-why="start">${t('vmx.start_again', 'Start again')}</button>` : ''}`;
  const { modal, close } = openVmDialog({
    id: 'modal-vm-why',
    title: t('vmx.why_title', 'Why {name} stopped', { name }),
    body,
    footer,
  });
  modal.querySelector('[data-why="copy"]')?.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(log);
      showToast(t('vmx.copied', 'Copied.'), 'info');
    } catch {
      showToast(t('vmx.copy_failed', 'This browser did not allow copying. Select the text and copy it.'), 'warning');
    }
  });
  const run = (key, fn) =>
    modal.querySelector(`[data-why="${key}"]`)?.addEventListener('click', () => {
      close();
      fn?.();
    });
  run('checks', actions.onChecks);
  run('edit', actions.onEdit);
  run('start', actions.onStart);
  return modal;
}

/**
 * What a machine that is off and short of memory needs ("See why and fix" on its tile): how much it
 * needs and how much is free for machines now, the machines that hold memory (running or paused),
 * and the way out: give it less memory in its Settings, or shut one of those down first (from its
 * own tile; this dialog starts and stops nothing).
 * @param {string} vmId
 * @param {{ onEdit?: () => void }} [actions]
 */
export function openRoomProblem(vmId, actions = {}) {
  const vm = vmState.list.find((v) => v.id === vmId) || { id: vmId };
  const name = vm.name || t('vmm.appliance', 'Virtual machine');
  const free = vmState.telemetry?.memory_budget?.safe_headroom_gb;
  const holders = vmState.list.filter((v) => v.id !== vmId && (v.state === 'running' || v.state === 'paused'));
  const body = html`<p class="vmx-why-text">${t(
    'vmcv.room_text',
    '{name} needs {want} GB of memory to start, and {free} GB is free for machines now.',
    { name, want: vm.ram_gb ?? '—', free: typeof free === 'number' ? free : '—' }
  )}</p>
    ${
      holders.length
        ? html`<p class="vmx-why-label">${t('vmcv.room_held', 'Memory held now:')}</p>
          <ul class="vmx-room-list">${holders.map(
            (v) =>
              html`<li><span>${v.name}</span><span class="vmx-muted">${t('vmcv.gb', '{gb} GB', { gb: v.ram_gb ?? '—' })}</span></li>`
          )}</ul>`
        : ''
    }
    <p class="vmx-why-tips">${t('vmcv.room_fix', 'Give it less memory in its Settings, or shut down one of the machines above first.')}</p>`;
  const footer = html`<button type="button" class="btn-pill-toggle is-small is-primary" data-why="edit">${t('vmcv.room_less', 'Give it less memory')}</button>`;
  const { modal, close } = openVmDialog({
    id: 'modal-vm-why',
    title: t('vmcv.room_title', 'Why {name} cannot start', { name }),
    body,
    footer,
  });
  modal.querySelector('[data-why="edit"]')?.addEventListener('click', () => {
    close();
    actions.onEdit?.();
  });
  return modal;
}
