/**
 * Windows speed settings (backend/services/vm_hyperv.py): the Hyper-V enlightenments a Windows
 * machine's processor shows it. New Windows machines have them on; machines made before keep the
 * processor they were installed with, and their Overview offers a one-click Turn on. The machine's
 * settings have the switch. Used from its next start either way.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { vmState } from './state.js';
import { mayManageVms } from './rights.js';

/** A Windows machine made before the speed settings: it has none yet (one turned off by hand has false). */
export const speedOff = (vm) => !!vm && vm.os_family === 'windows' && vm.windows_speed == null;

/** The Overview's hint with Turn on, for those who may change machines; "" otherwise. */
export function speedHintHtml(vm, manage = mayManageVms()) {
  if (!speedOff(vm) || !manage) return '';
  return html`<div class="vmx-note" role="note">${t('vmspd.hint', 'Windows runs smoother with its speed settings on. Used from its next start.')}
    <button type="button" class="btn-pill-toggle is-small" data-win-speed>${t('vmspd.turn_on', 'Turn on')}</button></div>`;
}

/** The switch in the machine's settings (Windows machines only). */
export function speedSwitchHtml(vm) {
  if (!vm || vm.os_family !== 'windows') return '';
  return html`<label class="vmx-check">
      <input type="checkbox" id="vm-edit-win-speed" ${vm.windows_speed ? 'checked' : ''} />
      <span>${t('vmspd.switch', 'Windows speed settings (Hyper-V enlightenments; used from its next start)')}</span>
    </label>`;
}

/** Turns the speed settings on (Turn on in the hint) and redraws. */
export async function turnOnSpeed(vmId, button = null) {
  button?.setAttribute('disabled', '');
  try {
    await api.put(`/api/vms/${encodeURIComponent(vmId)}`, { windows_speed: true });
    showToast(t('vmspd.on', 'Speed settings on: used from the machine’s next start.'), 'success');
  } catch (err) {
    button?.removeAttribute('disabled');
    showToast(err?.message || t('vmpd.failed', 'That did not work. Try again.'), 'error');
  }
  await vmState.reload?.();
}
