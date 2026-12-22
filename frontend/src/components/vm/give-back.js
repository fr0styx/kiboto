/**
 * Memory give-back (vmballoon-1): an idle machine hands the memory it does not use back to the NAS
 * (a virtio balloon with free-page reporting, backend/services/vm_balloon.py). New machines have it
 * on; a machine made before has no such field and keeps all its memory until someone turns it on,
 * which its Overview offers in one click (or "Not now", which keeps it off and stops offering). A
 * machine with a PCI device passed through never gets it: the device pins all of its memory.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { vmState } from './state.js';

/** The machine has a PCI device passed through (the setting is hidden then). */
export const hasPci = (vm) => (vm?.pci_passthrough || []).some((d) => d && d.slot);

/** The setting is on (a machine made before, with no field, is off). */
export const givesBack = (vm) => vm?.memory_give_back === true && !hasPci(vm);

/** A machine made before that never had the choice: its page offers it. */
export const offerGiveBack = (vm) => !!vm && vm.memory_give_back === undefined && !hasPci(vm);

const isWindows = (vm) => String(vm?.os_family || '').toLowerCase() === 'windows';

/** The settings checkbox (Processor & memory), or '' for a machine with a PCI device. */
export function giveBackFieldHtml(vm) {
  if (hasPci(vm)) return '';
  return html`<div>
    <label class="vmx-check">
      <input type="checkbox" id="vm-edit-give-back" ${givesBack(vm) ? 'checked' : ''} />
      <span>${t('vmgb.label', 'Give unused memory back to this Kiboto')}</span>
    </label>
    <p class="vmx-hint">${t('vmgb.hint', 'Memory the machine does not use goes to this Kiboto for its cache, and comes back when the machine needs it. Used from its next start.')}${
      isWindows(vm)
        ? html` ${t('vmgb.windows', 'Windows needs the Balloon driver and service from the guest tools disc (virtio-win).')}`
        : ''
    }</p>
  </div>`;
}

/** The PUT field: only when the box was changed, so saving other settings never decides for a
 *  machine made before. */
export function giveBackPayload(root) {
  const box = /** @type {HTMLInputElement | null} */ (root.querySelector('#vm-edit-give-back'));
  if (!box || box.checked === box.defaultChecked) return {};
  return { memory_give_back: box.checked };
}

/** The Overview's Memory fact: its size and whether it gives memory back, with the offer for a
 *  machine made before (for those who may change machines). */
export function memoryFact(vm, manage) {
  const gb = Number(vm?.ram_gb) || 0;
  let v = givesBack(vm)
    ? t('vmgb.fact_on', '{gb} GB · gives unused memory back', { gb })
    : t('vmgb.fact_off', '{gb} GB · keeps all of it', { gb });
  if (givesBack(vm) && isWindows(vm)) v += ` · ${t('vmgb.fact_win', 'needs the Balloon service inside')}`;
  const act =
    manage && offerGiveBack(vm)
      ? html`<button type="button" class="vmx-link" data-act="give-back">${t('vmgb.offer', 'Give unused memory back')}</button><button type="button" class="vmx-link" data-act="give-back-no">${t('vmgb.not_now', 'Not now')}</button>`
      : '';
  return { k: t('vmcv.memory', 'Memory'), v, act };
}

/** Turns it on (or keeps it off, "Not now") for a machine, from its next start. */
export async function setGiveBack(vm, on) {
  try {
    await api.put(`/api/vms/${encodeURIComponent(vm.id)}`, { memory_give_back: on });
  } catch (err) {
    showToast(err?.message || err?.detail || t('vmgb.failed', 'This was not saved. Try again.'), 'error');
    return false;
  }
  if (on)
    showToast(t('vmgb.done', '{name} gives unused memory back from its next start.', { name: vm.name }), 'success');
  vmState.reload?.();
  return true;
}

/** The Memory bar's figures: what running machines were given, what those that give memory back
 *  handed back (from their QEMU process's resident memory, the budget's given_back_gb), and what
 *  machines really hold (to one decimal when some was given back). */
export function heldMemory(mem) {
  const given = Number(mem?.allocated_vm_ram_gb) || 0;
  const back = Math.max(0, Math.min(Number(mem?.given_back_gb) || 0, given));
  const tenth = (n) => Math.round(n * 10) / 10;
  return { given, back: tenth(back), held: back ? tenth(given - back) : given };
}
