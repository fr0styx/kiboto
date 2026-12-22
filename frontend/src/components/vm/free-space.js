/**
 * "Free 6 GB" on a machine's Disk fact (vmcv-g): its disk file made smaller, so the space it holds
 * but the machine no longer uses goes back to the pool. Only while the machine is off; one confirm
 * naming the machine and the space (GET /api/vms/{id}/free-space reads its disk); the work is a
 * Jobs entry (POST). The disk as it was stays beside it until the machine has run from the
 * smaller one for a minute (vm_qemu.RAN_LONG_ENOUGH); then "Kept copy: 41 GB" on the same fact offers to remove it
 * (POST /api/vms/{id}/free-space/kept/remove). An administrator may instead go back to the kept copy
 * while the machine is off (POST /api/vms/{id}/free-space/kept/go-back, feat-vm-keptcopy): the smaller
 * disk and what the machine wrote to it since are deleted. backend/services/vm_compact.py has the rules.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes } from '../../format.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { vmState } from './state.js';
import { openVmDialog } from './dialog.js';
import { followVmJob, progressHtml, showProgress } from './jobs.js';
import { wholeGb } from './page-overview.js';
import { isRunning } from './words.js';
import { userMay } from './rdp-offer.js';

const errText = (err) => err?.message || err?.detail || '';

/** Why the disk can't be made smaller now, in the reader's language (the server's code). */
export function freeWhy(code, fallback = '') {
  const words = {
    running: t('vmfree.r_running', 'Shut it down first: its disk is made smaller only while the machine is off.'),
    copying: t('vmmv.r_copying', 'Its disks are being copied now.'),
    moving: t('vmmv.r_moving', 'It is being moved or restored now.'),
    kept: t('vmfree.r_kept', 'Remove the copy kept from the last time first.'),
    backup: t('vmfree.r_backup', 'A backup of it is running.'),
    linked: t('vmfree.r_linked', 'It is a linked copy, or other machines are linked copies of it.'),
    no_disk: t('vmfree.r_disk', 'Its disk is not a file in the machine’s own folder.'),
    format: t('vmfree.r_format', 'Only qcow2 and raw disks can be made smaller.'),
    holes: t('vmfree.r_holes', 'Its raw disk is on a file system that keeps no holes in files.'),
    reads_other: t('vmfree.r_other', 'Its disk reads another file.'),
    snapshots: t(
      'vmfree.r_snaps',
      'Its disk holds snapshots, and a smaller copy keeps only the disk as it is now. Delete them first.'
    ),
    encrypted: t('vmfree.r_encrypted', 'Its disk is encrypted.'),
    space: t('vmfree.r_space', 'There is not enough free space beside its disk for the smaller copy.'),
  };
  return words[code] || fallback;
}

/** The confirm's words once the disk was read: what happens, the space, and the room it needs. */
export function confirmHtml(name, got) {
  return html`<p>${t(
    'vmfree.how',
    'Kiboto writes a smaller copy of {name}’s disk beside it and checks every block of it against the disk; {name} then starts from the smaller one. The disk as it was stays beside it until {name} has run from the smaller one for a minute; remove it then to get the space back.',
    { name }
  )}</p>
    ${
      got.held_by_snapshots
        ? html`<p class="vmx-note is-warn vmfree-held">${t(
            'vmfree.held',
            'Snapshots of {name} still hold this space: about {gb} GB comes back only when they expire. Until then the pool holds the smaller copy as well.',
            { name, gb: wholeGb(got.reclaim_bytes) }
          )}</p>`
        : html`<p class="vmfree-gain"><strong>${t('vmfree.gain', 'About {gb} GB comes back', { gb: wholeGb(got.reclaim_bytes) })}</strong></p>`
    }
    <p class="vmx-hint">${t('vmfree.room', 'It needs {needs} free beside the disk; {free} is free.', {
      needs: formatBytes(got.needs_bytes),
      free: formatBytes(got.free_bytes),
    })} ${t('vmfree.no_start', '{name} can’t start while this runs.', { name })}</p>
    ${progressHtml()}`;
}

/**
 * The "Free N GB" dialog: while the machine runs it only says to shut it down; else it reads the
 * disk, then asks once, naming the machine and the space. When snapshots hold the space it says
 * that the space comes back only when they expire, and offers no "Free" (A11-REL-15).
 * @param {any} vm
 */
export function openFreeSpaceDialog(vm) {
  const name = vm.name || t('vmm.appliance', 'Virtual machine');
  const gb = wholeGb(vm.reclaim?.bytes || 0);
  const cancel = html`<button type="button" class="btn-pill-toggle is-small" data-x="cancel">${t('common.cancel', 'Cancel')}</button>`;
  const running = isRunning(vm) || ['paused', 'shutting_down'].includes(vm.state);
  const held = !!vm.reclaim?.held; // snapshots keep the space until they expire (A11-REL-15)
  const { modal, close } = openVmDialog({
    id: 'modal-vm-free',
    title: held
      ? t('vmfree.title_held', 'Make the disk of {name} smaller?', { name })
      : t('vmfree.title', 'Free {gb} GB on {name}?', { gb, name }),
    body: running
      ? html`<p>${t('vmfree.off_first', 'Shut {name} down first: its disk is made smaller only while it is off. Then press Free {gb} GB again.', { name, gb })}</p>`
      : html`<p class="vmfree-body" role="status">${t('vmfree.reading', 'Looking at its disk…')}</p>`,
    footer: running
      ? html`${cancel}<button type="button" class="btn-pill-toggle is-small is-primary" data-x="stop">${t('vmm.shutdown', 'Shut down')}</button>`
      : html`${cancel}<button type="button" class="btn-pill-toggle is-small is-primary" data-x="go" disabled title="${t('vmfree.reading', 'Looking at its disk…')}" data-i18n-title="vmfree.reading">${held ? t('vmfree.link_held', 'Make its disk smaller') : t('vmfree.link', 'Free {gb} GB', { gb })}</button>`,
  });
  modal.querySelector('[data-x="cancel"]')?.addEventListener('click', close);
  modal.querySelector('[data-x="stop"]')?.addEventListener('click', () => {
    close();
    vmState.act?.(vm.id, 'stop');
  });
  if (running) return modal;
  const go = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-x="go"]'));
  const body = /** @type {HTMLElement} */ (modal.querySelector('.vmx-dlg-body'));
  const ready = api
    .get(`/api/vms/${encodeURIComponent(vm.id)}/free-space`)
    .then((got) => {
      if (got?.why) {
        body.innerHTML = String(html`<p class="vmx-note is-warn">${freeWhy(got.why, got.refusal || '')}</p>`);
        go.hidden = true;
        return;
      }
      body.innerHTML = String(confirmHtml(name, got));
      const now = wholeGb(got.reclaim_bytes);
      const title = modal.querySelector('.smart-modal-title > span');
      if (title)
        title.textContent = got.held_by_snapshots
          ? t('vmfree.title_held', 'Make the disk of {name} smaller?', { name })
          : t('vmfree.title', 'Free {gb} GB on {name}?', { gb: now, name });
      go.textContent = got.held_by_snapshots
        ? t('vmfree.link_held', 'Make its disk smaller')
        : t('vmfree.link', 'Free {gb} GB', { gb: now });
      go.disabled = false;
      go.removeAttribute('title');
      go.removeAttribute('data-i18n-title');
    })
    .catch((err) => {
      body.innerHTML = String(html`<p class="vmx-note is-warn">${errText(err)}</p>`);
      go.hidden = true;
    });
  go.addEventListener('click', async () => {
    go.disabled = true;
    try {
      const res = await api.post(`/api/vms/${encodeURIComponent(vm.id)}/free-space`, {});
      const end = await followVmJob(res.job_id, (job) =>
        showProgress(modal, job, t('jobs.t.vm_compact', 'Free space on {name}', { name }))
      );
      if (end.status === 'cancelled') return close();
      if (end.status === 'error') throw new Error(end.error || t('vmx.err_generic', 'It stopped with an error.'));
      showToast(
        t('vmfree.done', '{name}’s disk is smaller. Start it once, then remove the kept copy to get the space back.', {
          name,
        }),
        'success'
      );
      close();
      vmState.reload?.();
    } catch (err) {
      go.disabled = false;
      showToast(t('vmfree.failed', 'The disk was not made smaller: {error}', { error: errText(err) }), 'error');
    }
  });
  /** @type {any} */ (modal).ready = ready;
  return modal;
}

/**
 * "Kept copy: 41 GB": the disk as it was before it was made smaller. Once the machine has started
 * from the smaller one it can go, after a yes; before, the dialog says why it stays.
 * @param {any} vm
 */
export function openKeptCopyDialog(vm) {
  const name = vm.name || t('vmm.appliance', 'Virtual machine');
  const kept = vm.compact_kept || {};
  const size = formatBytes(kept.bytes || 0);
  const may = !!kept.started;
  const back = userMay('system:config'); // only an administrator, as the server allows
  const on = isRunning(vm);
  const { modal, close } = openVmDialog({
    id: 'modal-vm-kept',
    title: t('vmfree.kept_title', 'The disk as it was'),
    body: html`<p>${t('vmfree.kept_what', 'The disk of {name} as it was before it was made smaller is kept beside it: {size}.', { name, size })}</p>
      <p>${
        may
          ? t('vmfree.kept_may', '{name} has run from its smaller disk. Remove the kept copy to get the space back.', {
              name,
            })
          : t('vmfree.kept_wait', 'It stays until {name} has run from its smaller disk for a minute.', { name })
      }</p>
      ${back && on ? html`<p class="vmx-muted">${t('vmfree.back_off', 'Shut {name} down first to go back to the kept copy.', { name })}</p>` : ''}`,
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-x="cancel">${t('diagnostics.close_btn', 'Close')}</button>
      ${back ? html`<button type="button" class="btn-pill-toggle is-small" data-x="back">${t('vmfree.back', 'Go back to the kept copy')}</button>` : ''}
      ${may ? html`<button type="button" class="btn-pill-toggle is-small is-danger" data-x="remove">${t('vmfree.remove', 'Remove the kept copy')}</button>` : ''}`,
  });
  modal.querySelector('[data-x="cancel"]')?.addEventListener('click', close);
  const backBtn = /** @type {HTMLButtonElement | null} */ (modal.querySelector('[data-x="back"]'));
  if (backBtn) backBtn.disabled = on; // its disk is changed only while the machine is off
  backBtn?.addEventListener('click', () => {
    close();
    showDangerConfirm(
      t('vmfree.back', 'Go back to the kept copy'),
      t(
        'vmfree.back_q',
        'Put {name} back on its disk as it was ({size})? The smaller disk, and everything {name} wrote to it since, is deleted. It can’t be brought back.',
        { name, size }
      ),
      async () => {
        try {
          await api.post(`/api/vms/${encodeURIComponent(vm.id)}/free-space/kept/go-back`, {});
          showToast(t('vmfree.back_done', '{name} is back on its disk as it was.', { name }), 'success');
        } catch (err) {
          showToast(t('vmset.not_changed', 'Not changed: {error}', { error: errText(err) }), 'error');
        }
        vmState.reload?.();
      }
    );
  });
  modal.querySelector('[data-x="remove"]')?.addEventListener('click', () => {
    close();
    showDangerConfirm(
      t('vmfree.remove', 'Remove the kept copy'),
      t('vmfree.remove_q', 'Delete the disk of {name} as it was ({size})? It can’t be brought back.', { name, size }),
      async () => {
        try {
          await api.post(`/api/vms/${encodeURIComponent(vm.id)}/free-space/kept/remove`, {});
          showToast(t('vmfree.removed', 'The kept copy was deleted.'), 'success');
        } catch (err) {
          showToast(t('vmset.not_changed', 'Not changed: {error}', { error: errText(err) }), 'error');
        }
        vmState.reload?.();
      }
    );
  });
  return modal;
}
