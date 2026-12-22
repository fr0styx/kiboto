/**
 * "Changes apply after a restart" (VMDetail board): settings changed while the machine runs wait for
 * its next start (the server lists them: vm.pending, backend/services/vm_pending.py). The banner says
 * them in words, with Undo changes (puts back what it started with) and Shut down and apply (the
 * machine's power button, then a start with the new settings; a reboot inside would keep the old).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatDate } from '../../format.js';
import { showToast } from '../../toast.js';
import { vmState } from './state.js';
import { mayManageVms } from './rights.js';

/** A setting's name in words, for a change the banner does not spell out. */
function what(key) {
  return (
    {
      machine: t('vmpd.k_machine', 'the chipset'),
      firmware: t('vmpd.k_firmware', 'the start-up firmware'),
      secure_boot: t('vmx.f_secure', 'Secure Boot'),
      disk_bus: t('vmpd.k_bus', 'how the disk is attached'),
      video_adapter: t('vmpd.k_video', 'the graphics adapter'),
      tpm_enabled: t('vmpd.k_tpm', 'the security chip'),
      boot_order: t('vmpd.k_boot', 'what it starts from'),
      bridge: t('vmpd.k_net', 'the network'),
      mac: t('vmpd.k_net', 'the network'),
      nic_vlan: t('vmpd.k_net', 'the network'),
      nic_model: t('vmpd.k_net', 'the network'),
      more_nics: t('vmpd.k_net', 'the network'),
      cpu_affinity: t('vmpd.k_threads', 'the processor threads it uses'),
      sockets: t('vmcpu.k_layout', 'the processor layout'),
      cores: t('vmcpu.k_layout', 'the processor layout'),
      threads: t('vmcpu.k_layout', 'the processor layout'),
      clipboard_channel: t('vmpd.k_clip', 'copy and paste'),
      windows_speed: t('vmspd.k_speed', 'the Windows speed settings'),
      memory_give_back: t('vmpd.k_give_back', 'giving unused memory back'),
      usb_passthrough: 'USB',
      pci_passthrough: 'PCI',
      host_shares: t('vmpd.k_shares', 'shared folders'),
      secondary_disks: t('vmpd.k_disks', 'extra disks'),
    }[key] || key
  );
}

const LIST_KIND = { usb_passthrough: 'USB', pci_passthrough: 'PCI' };

/** One change in words: "memory 8 → 12 GB", "the label printer (USB) added", "the network changed". */
export function changeWords(c) {
  if (c.key === 'ram_gb') return t('vmpd.mem', 'memory {was} → {now} GB', { was: c.was ?? '—', now: c.now ?? '—' });
  if (c.key === 'vcpus') return t('vmpd.cpu', 'processors {was} → {now}', { was: c.was ?? '—', now: c.now ?? '—' });
  if (Array.isArray(c.added) || Array.isArray(c.removed)) {
    const kind = LIST_KIND[c.key];
    const name = (n) => (kind ? `${n} (${kind})` : n);
    const out = [];
    for (const n of c.added || []) out.push(t('vmpd.added', '{name} added', { name: name(n) }));
    for (const n of c.removed || []) out.push(t('vmpd.removed', '{name} removed', { name: name(n) }));
    if (out.length) return out.join(', ');
  }
  return t('vmpd.changed', '{what} changed', { what: what(c.key) });
}

/** All the changes as one sentence part, joined the way the page's language joins a list. */
export function pendingWords(list) {
  const parts = [...new Set((list || []).map(changeWords))]; // sockets, cores and threads: one layout
  try {
    const lang = document.documentElement.lang || 'en';
    return new Intl.ListFormat(lang, { type: 'conjunction' }).format(parts);
  } catch {
    return parts.join(', ');
  }
}

/** The banner, or '' when nothing waits. Only someone who may change machines gets the buttons. */
export function pendingHtml(vm, manage = mayManageVms()) {
  const list = Array.isArray(vm?.pending) ? vm.pending : [];
  if (!list.length) return '';
  return html`<div class="vmpg-pending" role="status">
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>
    <p><strong>${t('vmpd.title', 'Changes apply after a restart:')}</strong> ${pendingWords(list)}.</p>
    ${
      manage
        ? html`<div class="vmpg-pending-acts">
          <button type="button" class="btn-pill-toggle is-small" data-pending="undo">${t('vmpd.undo', 'Undo changes')}</button>
          <button type="button" class="btn-pill-toggle is-small is-warn" data-pending="apply">${t('vmpd.apply', 'Shut down and apply')}</button>
        </div>`
        : ''
    }
  </div>`;
}

/** The machine could not be saved as it was at the last NAS shutdown and was shut down instead
 *  (VM Settings › When the NAS shuts down › Save them as they are): why, until it is dismissed. */
export function savedNoteHtml(vm, manage = mayManageVms()) {
  const note = vm?.save_failed;
  if (!note) return '';
  const words = {
    pci: t('vmpd.ns_pci', 'A device passed through to it (a graphics card or another PCI card) can’t be saved.'),
    disk: t('vmpd.ns_disk', 'Its disk is not a qcow2 image, which is where a saved machine is kept.'),
    extra_disk: t('vmpd.ns_extra', 'One of its extra disks is not a qcow2 image, so the machine can’t be saved.'),
  };
  const why = words[note.code] || note.why || '';
  const when = note.at ? formatDate(note.at * 1000, { weekday: 'short', hour: '2-digit', minute: '2-digit' }) : '';
  return html`<div class="vmpg-pending is-note" role="status">
    <p><strong>${t('vmpd.not_saved', 'Not saved when this Kiboto shut down ({when}):', { when })}</strong> ${why} ${t(
      'vmpd.shut_instead',
      'It was shut down instead.'
    )}</p>
    ${
      manage
        ? html`<div class="vmpg-pending-acts"><button type="button" class="btn-pill-toggle is-small" data-pending="save-ok">${t('vmd.dismiss', 'Dismiss')}</button></div>`
        : ''
    }
  </div>`;
}

/**
 * Runs a banner button for the machine: Undo changes or Shut down and apply, then reads the list again.
 * @param {string} vmId
 * @param {string} which "undo" or "apply"
 */
export async function runPending(vmId, which) {
  const id = encodeURIComponent(vmId);
  try {
    if (which === 'save-ok') await api.post(`/api/vms/${id}/save-note/dismiss`, {});
    else if (which === 'undo') {
      await api.post(`/api/vms/${id}/undo-changes`, {});
      showToast(t('vmpd.undone', 'The changes were undone.'), 'success');
    } else {
      await api.post(`/api/vms/${id}/clean-restart?apply=true`, {});
      showToast(t('vmpd.applying', 'Shutting down: it starts again with the new settings.'), 'info');
    }
  } catch (err) {
    showToast(err?.message || t('vmpd.failed', 'That did not work. Try again.'), 'error');
  }
  await vmState.reload?.();
}
