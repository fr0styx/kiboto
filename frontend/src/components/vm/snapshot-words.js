/**
 * What the snapshots dialog says (VM rebuild): a live snapshot keeps the memory and all disks, and
 * going back to one restores the memory too; going back offers to take a snapshot of now first.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { formatDateTime } from '../../format.js';
import { openVmDialog } from './dialog.js';
import { isOff } from './power.js';

/** The rule under the dialog's title, for a machine that is off or running. */
export function liveRule(vm) {
  return isOff(vm)
    ? t('vmx.snap_off', 'A snapshot keeps all its disks as they are now, so you can go back to them.')
    : t(
        'vmx.snap_live',
        'While {name} runs, a snapshot keeps its memory and all its disks; it pauses for a moment. Going back to it restores the memory too, so it carries on where it was.',
        { name: vm?.name || '' }
      );
}

/** A snapshot's kind in words. */
export const snapKind = (s) =>
  s?.is_live ? t('vmx.snap_kind_live', 'Memory and all disks') : t('vmx.snap_kind_disk', 'All disks');

/**
 * Asks before going back to a snapshot, with "take a snapshot first" ticked, then goes back.
 * @param {any} vm
 * @param {{ name: string, is_live?: boolean }} snap
 * @param {() => void} after
 */
export function askRevert(vm, snap, after) {
  const { modal, close } = openVmDialog({
    id: 'modal-vm-revert',
    title: t('vmx.revert_title', 'Go back to “{snap}”?', { snap: snap.name }),
    body: html`<p>${t('vsn.revert_q', 'Go back to the snapshot “{snap}” of {name}? Changes made since then are lost.', {
      snap: snap.name,
      name: vm.name,
    })}</p>
      ${
        snap.is_live
          ? html`<p class="vmx-hint">${t('vmx.revert_live', 'This snapshot has the memory too: the machine carries on from the moment it was taken.')}</p>`
          : ''
      }
      <label class="vmx-check"><input type="checkbox" id="vmx-pre-snap" checked />
        <span>${t('vmx.revert_first', 'Take a snapshot of now first, so you can come back')}</span></label>`,
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-x="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small is-danger" data-x="go">${t('vmx.revert_go', 'Go back')}</button>`,
  });
  modal.querySelector('[data-x="cancel"]')?.addEventListener('click', close);
  const go = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-x="go"]'));
  go.addEventListener('click', async () => {
    const first = !!(/** @type {HTMLInputElement | null} */ (modal.querySelector('#vmx-pre-snap'))?.checked);
    go.disabled = true;
    try {
      const res = await api.post(
        `/api/vms/${encodeURIComponent(vm.id)}/snapshots/${encodeURIComponent(snap.name)}/revert`,
        {
          pre_revert_snapshot: first,
        }
      );
      const kept = res?.pre_revert_snapshot;
      showToast(
        kept
          ? t('vmx.reverted_kept', '{name} is back at “{snap}”. Before that, “{kept}” was taken.', {
              name: vm.name,
              snap: snap.name,
              kept,
            })
          : t('toast.rolled_back_vm_to_snapshot', "Rolled back VM '{name}' to snapshot '{snapName}'.", {
              name: vm.name,
              snapName: snap.name,
            }),
        'success'
      );
      close();
      after();
    } catch (err) {
      go.disabled = false;
      showToast(t('toast.revert_failed', 'Revert failed: {error}', { error: err.message || err.detail }), 'error');
    }
  });
  return modal;
}

/** The last scheduled snapshot's failure in words, or "". */
export function scheduleFailure(state) {
  const status = String(state?.last_status || '').toLowerCase();
  const failed = status === 'failed' || status === 'error' || status.startsWith('error') || !!state?.last_error;
  if (!failed) return '';
  const why = state?.last_error || (status.startsWith('error:') ? String(state.last_status).slice(6).trim() : '');
  const when = state?.last_run ? formatDateTime(Number(state.last_run) * 1000, undefined, '') : '';
  return t('vmx.sched_failed', 'The last scheduled snapshot failed{when}: {why}', {
    when: when ? ` (${when})` : '',
    why: why || t('vmx.err_generic', 'It stopped with an error.'),
  });
}
