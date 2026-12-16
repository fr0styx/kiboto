/**
 * VM Settings › Where machines live › Change (vmcv-c): a pool for new machines' disks, and the
 * machines made before that move with them, each only while it is off; or a pool for new disc
 * images (the images kept before stay where they are). The pools and their free space come from
 * the server (GET /api/vms/household's choices.places, from the last reading: no drive is woken to
 * list them); which machines can move, and why the others can't, from GET /api/vms/household/moves.
 * The move itself is a Jobs entry (POST /api/vms/household/moves); the old disks stay until each machine
 * has started from its new place, then "Remove the old copies" deletes them.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes } from '../../format.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { openVmDialog } from './dialog.js';

const errText = (err) => err?.message || err?.detail || '';

/** One pool as a choice: its name, its free space from the last reading, and a moon when asleep. */
function choiceHtml(c, kind, current) {
  const path = kind === 'images' ? c.images : c.machines;
  const free = c.space ? t('vmmv.free', '{size} free', { size: formatBytes(c.space.free) }) : '';
  return html`<label class="vmset-radio${path === current ? ' is-on' : ''}"
    ><input type="radio" name="vmmv-place" value="${path}" ${path === current ? 'checked' : ''} />
    <span class="vmset-radio-text"><span class="vmset-label">${c.pool}</span
      ><span class="vmx-hint">${[free, c.asleep ? t('vmmv.asleep', 'Its drives are asleep') : ''].filter(Boolean).join(' · ')}</span></span
    ></label>`;
}

/** Why a machine can't move now, in the reader's language (the server's code, else its English). */
export function whyWords(m) {
  const words = {
    running: t('vmmv.r_running', 'Shut it down first: disks are copied only while a machine is off.'),
    copying: t('vmmv.r_copying', 'Its disks are being copied now.'),
    moving: t('vmmv.r_moving', 'It is being moved or restored now.'),
    old_copies: t('vmmv.r_old', 'Remove the old copies of its last move first.'),
    linked: t('vmmv.r_linked', 'It is a linked copy of another machine, and moves only with it.'),
    has_links: t('vmmv.r_links', 'Other machines are linked copies of it, so it can’t move.'),
    no_disk: t('vmmv.r_disk', 'Its disk was not found.'),
    there: t('vmmv.r_there', 'It is there already.'),
    space: t('vmmv.r_space', 'There is not enough free space there.'),
  };
  return words[m?.why] || m?.refusal || '';
}

/** The machines made before, each with a tick, or the reason it can't move now. */
export function machinesHtml(list) {
  if (!list.length) return html`<p class="vmx-hint">${t('vmmv.none', 'No machines yet.')}</p>`;
  return html`<ul class="vmmv-list">
    ${list.map(
      (m) => html`<li><label class="vmmv-row${m.refusal ? ' is-off' : ''}"
        ><input type="checkbox" data-move="${m.id}" ${m.refusal ? html`disabled title="${whyWords(m)}"` : ''} />
        <span class="vmset-label">${m.name}</span>
        <span class="vmx-hint">${m.refusal ? whyWords(m) : formatBytes(m.bytes)}</span></label
      ></li>`
    )}
  </ul>`;
}

async function drawMachines(modal, to) {
  const slot = /** @type {HTMLElement | null} */ (modal.querySelector('[data-mv-list]'));
  if (!slot) return;
  slot.innerHTML = html`<p class="vmx-hint">${t('vmmv.reading', 'Reading the machines…')}</p>`;
  const got = await api.get(`/api/vms/household/moves?to=${encodeURIComponent(to)}`).catch(() => null);
  if (!modal.isConnected) return;
  slot.innerHTML = got
    ? machinesHtml(got.machines || [])
    : html`<p class="vmx-hint">${t('vmmv.not_read', 'The machines could not be read.')}</p>`;
}

/**
 * Opens the dialog for new machines ("machines") or disc images ("images").
 * @param {'machines'|'images'} kind
 * @param {any} house GET /api/vms/household
 * @param {() => void} done after a change, to draw the page again
 */
export function openPlaceDialog(kind, house, done) {
  const choices = house?.choices?.places || [];
  const current = kind === 'images' ? house?.places?.images : house?.places?.machines;
  const machines = kind === 'machines';
  const { modal, close } = openVmDialog({
    id: 'modal-vm-place',
    title: machines ? t('vmmv.title', 'Where new machines live') : t('vmmv.title_images', 'Where new disc images go'),
    body: html`<div class="vmset-radios" role="radiogroup" aria-label="${t('vmmv.pool', 'Pool')}" data-i18n-aria-label="vmmv.pool">
        ${choices.map((c) => choiceHtml(c, kind, current))}
      </div>
      ${
        machines
          ? html`<h3 class="vmmv-h">${t('vmmv.move', 'Also move machines made before')}</h3>
            <p class="vmx-hint">${t(
              'vmmv.move_how',
              'Each disk is copied while its machine is off and checked before the machine uses it. The old disks stay until it has started from the new place.'
            )}</p>
            <div data-mv-list></div>`
          : html`<p class="vmx-hint">${t('vmmv.images_note', 'New images go there. Images kept before stay where they are.')}</p>`
      }`,
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-mv="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-mv="save">${t('common.save', 'Save')}</button>`,
  });
  const chosen = () =>
    /** @type {HTMLInputElement | null} */ (modal.querySelector('input[name="vmmv-place"]:checked'))?.value || '';
  if (machines && chosen()) void drawMachines(modal, chosen());
  modal.addEventListener('change', (e) => {
    const input = /** @type {HTMLInputElement} */ (e.target);
    if (input.name !== 'vmmv-place') return;
    for (const l of modal.querySelectorAll('.vmset-radio')) l.classList.toggle('is-on', l.contains(input));
    if (machines) void drawMachines(modal, input.value);
  });
  modal.querySelector('[data-mv="cancel"]')?.addEventListener('click', close);
  modal.querySelector('[data-mv="save"]')?.addEventListener('click', async () => {
    const to = chosen();
    if (!to) return close();
    const ids = [
      .../** @type {NodeListOf<HTMLInputElement>} */ (modal.querySelectorAll('input[data-move]:checked')),
    ].map((i) => i.dataset.move || '');
    try {
      await api.put('/api/vms/household', { [machines ? 'disks_place' : 'images_place']: to });
      if (ids.length) {
        await api.post('/api/vms/household/moves', { to, ids });
        showToast(t('vmmv.started', 'The move started. Follow it in Tasks.'), 'success');
      } else showToast(t('vmhs.saved', 'Saved.'), 'success');
      close();
      done();
    } catch (err) {
      showToast(t('vmset.not_changed', 'Not changed: {error}', { error: errText(err) }), 'error');
    }
  });
  return modal;
}

/** The machines whose old disks are kept after a move, and the button once they may go. */
export function oldCopiesHtml(list, admin) {
  if (!list?.length) return '';
  const ready = list.filter((c) => c.ready);
  const size = formatBytes(list.reduce((n, c) => n + (c.bytes || 0), 0));
  return html`<div class="vmset-field vmmv-old">
    <span class="vmx-hint">${t('vmmv.old', 'Old copies kept: {names} ({size}).', {
      names: list.map((c) => c.name).join(', '),
      size,
    })}
      ${ready.length === list.length ? '' : t('vmmv.old_wait', 'Each stays until its machine has started from the new place.')}</span>
    ${
      admin && ready.length
        ? html`<button type="button" class="vmx-link vmset-warn" data-set="old-copies">${t('vmmv.remove', 'Remove the old copies')}</button>`
        : ''
    }
  </div>`;
}

/** "Remove the old copies" of every machine that has started from its new place, after a yes. */
export function removeOldCopies(list, done) {
  const ready = (list || []).filter((c) => c.ready);
  if (!ready.length) return;
  showDangerConfirm(
    t('vmmv.remove', 'Remove the old copies'),
    t('vmmv.remove_q', 'Delete the old disks of {names}? They can’t be brought back.', {
      names: ready.map((c) => c.name).join(', '),
    }),
    async () => {
      try {
        for (const c of ready) await api.post(`/api/vms/${encodeURIComponent(c.id)}/old-copies/remove`, {});
        showToast(t('vmmv.removed', 'The old copies were deleted.'), 'success');
      } catch (err) {
        showToast(t('vmset.not_changed', 'Not changed: {error}', { error: errText(err) }), 'error');
      }
      done();
    }
  );
}
