// A virtual machine's power: the questions asked before an action, what a card shows while its
// machine shuts down, and the small rules the forms share (SET-07).
// "Shut down" asks the system inside and never ends it; only "Turn off now" does. "Restart" is a clean
// restart (the system inside restarts itself); "Force restart" is the reset button (VM redesign).

import { escapeHtml } from '../../utils.js';
import { showConfirmToast, showDangerConfirm } from '../../toast.js';
import { t } from '../../i18n.js';

/** True while a machine has been asked to shut down and still runs. */
export const isShuttingDown = (vm) => vm?.state === 'shutting_down';

/** True when no part of the machine runs: only then are snapshots made, restored or deleted. */
export const isOff = (vm) => !['running', 'paused', 'shutting_down'].includes(String(vm?.state || 'stopped'));

/** The read-only choice of a shared folder. The create form saved it as mode "ro", the edit form
 *  as readonly true, and each form read only its own. */
export const shareReadOnly = (share) => share?.mode === 'ro' || share?.readonly === true;

/** A shared folder as both forms now save it. */
export function shareRecord(hostPath, mountTag, driver, readOnly) {
  return { host_path: hostPath, mount_tag: mountTag, driver, mode: readOnly ? 'ro' : 'rw', readonly: !!readOnly };
}

/** The server's list of snapshots. It is a plain list; the dialog read `data.snapshots` and so
 *  always showed "No snapshots yet". */
export const snapshotList = (data) => (Array.isArray(data) ? data : data?.snapshots || []);

/** True while a clean restart is under way (the server waits up to two minutes for it). */
export const isRestarting = (vm) => !!vm?.restarting;

/** Whether the list should be read again by itself: while a machine shuts down or restarts. */
export const needsWatching = (vms) => (vms || []).some((vm) => isShuttingDown(vm) || isRestarting(vm));

/**
 * Asks before a power action and calls `run` on yes. Shut down, Turn off now and Restart are
 * asked about; anything else runs at once.
 * @param {string} action
 * @param {string} name
 * @param {() => void} run
 */
export function askPower(action, name, run) {
  if (action === 'stop' || action === 'acpi_shutdown') {
    showConfirmToast(
      t('vmp.shutdown_title', 'Shut down {name}?', { name }),
      t(
        'vmp.shutdown_msg',
        'The system inside is asked to shut down, as if you pressed its power button. Kiboto waits for it and does not end it.'
      ),
      run,
      null,
      { okText: t('vmm.shutdown', 'Shut down'), destructive: false }
    );
    return;
  }
  if (action === 'force_off') {
    showDangerConfirm(
      t('vmp.off_title', 'Turn off {name} now?', { name }),
      t(
        'vmp.off_msg',
        'This is like pulling the plug. Work that was not saved inside is lost, and its disk can be damaged.'
      ),
      run,
      null,
      { okText: t('vmm.force_stop', 'Turn off now') }
    );
    return;
  }
  if (action === 'restart') {
    showConfirmToast(
      t('vmp.restart_title', 'Restart {name}?', { name }),
      t(
        'vmpg.restart_msg',
        'The system inside is asked to restart, as if you chose Restart in it. If it has not come back after two minutes, Kiboto offers Force restart.'
      ),
      run,
      null,
      { okText: t('vmm.restart', 'Restart'), destructive: false }
    );
    return;
  }
  if (action === 'force_restart' || action === 'reboot') {
    showDangerConfirm(
      t('vmpg.force_restart_title', 'Force {name} to restart?', { name }),
      t(
        'vmp.restart_msg',
        'This presses its reset button. The system inside is not shut down first, so work that was not saved is lost.'
      ),
      run,
      null,
      { okText: t('vmpg.force_restart', 'Force restart') }
    );
    return;
  }
  run();
}

/**
 * What to say once the server has answered an action.
 * @param {string} action
 * @param {string | undefined} state the state the server answered with
 * @param {string} name
 * @returns {{ text: string, tone: string }}
 */
export function powerToast(action, state, name) {
  if (state === 'shutting_down')
    return { text: t('vmp.asked', '{name} was asked to shut down.', { name }), tone: 'info' };
  if (action === 'stop' || action === 'acpi_shutdown')
    return { text: t('vmp.is_off', '{name} is off.', { name }), tone: 'success' };
  if (action === 'force_off') return { text: t('vmp.turned_off', '{name} was turned off.', { name }), tone: 'success' };
  if (action === 'start') return { text: t('vmp.started', '{name} started.', { name }), tone: 'success' };
  if (action === 'restart') return { text: t('vmpg.restarting', '{name} is restarting.', { name }), tone: 'info' };
  if (action === 'force_restart' || action === 'reboot')
    return { text: t('vmp.restarted', '{name} was restarted.', { name }), tone: 'success' };
  if (action === 'pause') return { text: t('vmp.paused', '{name} is paused.', { name }), tone: 'success' };
  if (action === 'resume') return { text: t('vmp.resumed', '{name} runs again.', { name }), tone: 'success' };
  return { text: t('toast.vm_action_completed', "VM action '{action}' completed", { action }), tone: 'success' };
}

export function shutdownNote(vm) {
  return vm.turn_off_offered
    ? t('vmp.shutting_late', 'Still on after two minutes. Check the console for a prompt or a missing boot disk.')
    : t('vmp.shutting', 'Waiting for the machine to turn off.');
}

/** The state note and power control while waiting for a shutdown. Offer
 *  "Turn off now" once the server offers it (after two minutes). */
export function shuttingDownActionsHtml(vm) {
  const id = escapeHtml(vm.id);
  if (!vm.turn_off_offered) {
    return `<span class="vm-shutting-note vmm-xs-muted" role="status">${escapeHtml(shutdownNote(vm))}</span>`;
  }
  return `
    <span class="vm-shutting-note is-late vmm-xs-muted" role="status">${escapeHtml(shutdownNote(vm))}</span>
    <button type="button" class="btn-pill-toggle is-small is-danger btn-vm-action btn-vm-stop btn-vm-force-off vmx-act vmm-grow-2" data-id="${id}" data-act="force_off">
      <svg width="11" height="11" viewBox="0 0 24 24" fill="currentColor"><rect x="5" y="5" width="14" height="14" rx="2"/></svg>
      <span>${escapeHtml(t('vmm.force_stop', 'Turn off now'))}</span>
    </button>`;
}

/** The buttons of a card or page while its machine restarts: a note at first, and "Force restart"
 *  (the reset button) once the server has waited two minutes for it. */
export function restartingActionsHtml(vm) {
  if (!vm.restart_late) {
    return `<span class="vm-shutting-note vmx-restart-note vmm-xs-muted" role="status">${escapeHtml(t('vmpg.restarting_note', 'Restarting. The system inside is starting again.'))}</span>`;
  }
  return `
    <span class="vm-shutting-note vmx-restart-note is-late vmm-xs-muted" role="status">${escapeHtml(t('vmpg.restart_late', 'Has not come back after two minutes.'))}</span>
    <button type="button" class="btn-pill-toggle is-small is-danger vmx-act" data-act="force_restart">${escapeHtml(t('vmpg.force_restart', 'Force restart'))}</button>`;
}
