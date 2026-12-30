/**
 * A graphics card's choices in a machine's settings (backend/services/vm_gpu.py), under the card in
 * the Devices list, each off until chosen: all its functions as one device (its sound part carries
 * HDMI audio), the card as the machine's screen (Primary GPU: no emulated screen, so the browser
 * console shows no picture) and its own vBIOS file, read from the card on Kiboto OS (the admin's
 * password; the machine off) or uploaded. The two switches are saved with the settings; the vBIOS
 * file is read, uploaded or removed at once. All of it is used from the machine's next start.
 */
import { ApiError, api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { passwordWords, withPassword } from './devices-page.js';

/** A display device (class 03xx): a graphics card or a 3D controller. */
export { isPrimaryHostRenderGpu, primaryRenderGpuBlastBannerHtml } from './gpu-blast.js';
export const isDisplay = (dev) => /^(0x)?03/.test(String(dev?.class_code || ''));

const head = (slot) =>
  String(slot || '')
    .replace(/^0000:/, '')
    .replace(/\.[0-7]$/, '');

/**
 * The functions of the card in a slot, from GET /api/vms/iommu-groups: its sound part and any other
 * function of the same slot.
 * @param {string} slot
 * @param {any[]} groups
 */
export function functionsOf(slot, groups) {
  const want = head(slot);
  return (groups || [])
    .flatMap((g) => g?.devices || [])
    .map((d) => String(d.slot || '').replace(/^0000:/, ''))
    .filter((s) => head(s) === want)
    .sort();
}

/** What the browser console shows with the card as the screen, and the ways that do show it. */
export const primaryWarning = () =>
  t(
    'vmgpu.primary_warn',
    'With the card as its screen, the browser console shows no picture. Connect with Remote Desktop or Sunshine (played with Moonlight), or plug a monitor into the card.'
  );

/**
 * The choices under a chosen display card.
 * @param {{ slot: string, all_functions?: boolean, primary?: boolean, rom?: boolean }} entry
 * @param {string[]} functions the card's functions (functionsOf)
 * @param {boolean} [canRead] the NAS reads a card's vBIOS itself (Kiboto OS); else only an upload
 */
export function gpuOptionsHtml(entry, functions, canRead = true) {
  return html`<div class="vmx-choices vm-gpu-opts" data-gpu="${entry.slot}">
    ${
      functions.length > 1
        ? html`<label class="vmx-check"><input type="checkbox" data-gpu-opt="all_functions" ${entry.all_functions ? 'checked' : ''} />
          <span>${t('vmgpu.all', 'All functions: its sound part (HDMI audio) goes with it, as one device')}</span></label>`
        : ''
    }
    <label class="vmx-check"><input type="checkbox" data-gpu-opt="primary" ${entry.primary ? 'checked' : ''} />
      <span>${t('vmgpu.primary', 'Primary GPU: the card is the machine’s screen')}</span></label>
    ${entry.primary ? html`<p class="vmx-note is-warn" role="note">${primaryWarning()}</p>` : ''}
    <p class="vmx-hint">${
      entry.rom
        ? t('vmgpu.rom_own', 'Starts with its own vBIOS file.')
        : t('vmgpu.rom_card', 'Starts with the vBIOS the card has. Some cards need a clean copy of it.')
    }</p>
    <div class="vmx-actions">
      ${canRead ? html`<button type="button" class="btn-pill-toggle is-small is-ghost" data-gpu-rom="read">${t('vmgpu.rom_read', 'Read it from the card')}</button>` : ''}
      <label class="btn-pill-toggle is-small is-ghost">${t('vmgpu.rom_upload', 'Upload a .rom file')}
        <input type="file" class="sr-only" accept=".rom,.bin" data-gpu-rom="upload" /></label>
      ${entry.rom ? html`<button type="button" class="btn-pill-toggle is-small is-ghost" data-gpu-rom="remove">${t('vmgpu.rom_remove', 'Use the card’s own again')}</button>` : ''}
    </div>
  </div>`;
}

const romUrl = (vmId, slot) => `/api/vms/${encodeURIComponent(vmId)}/pci/${encodeURIComponent(slot)}/rom`;

/** Reads the card's vBIOS on Kiboto OS (asks for the admin's password); true when it was read. */
export async function readRom(vmId, entry) {
  const words = passwordWords(
    t('vmgpu.pw_read', 'Kiboto reads the card’s vBIOS into the machine’s folder. The machine must be off.')
  );
  const done = await withPassword(`${romUrl(vmId, entry.slot)}/read`, {}, words);
  if (!done) return false;
  entry.rom = true;
  return true;
}

/** Uploads a .rom file for the card; the server checks it (size, 55 AA, the card's maker). */
export async function uploadRom(vmId, entry, file) {
  const res = await api.postRaw(romUrl(vmId, entry.slot), file, {
    headers: { 'Content-Type': 'application/octet-stream' },
  });
  if (!res.ok) throw await ApiError.from(res);
  entry.rom = true;
}

/** The machine starts with the card's own ROM again. */
export async function removeRom(vmId, entry) {
  await api.delete(romUrl(vmId, entry.slot));
  delete entry.rom;
}

const failed = (err) =>
  showToast(t('vmgpu.rom_failed', 'The vBIOS was not changed: {error}', { error: err?.message || '' }), 'error');
const saved = () => showToast(t('vmgpu.rom_saved', 'Saved. The machine uses it from its next start.'), 'success');

/**
 * The choices under the cards of a list: a switch changes the entry (saved with the settings), the
 * vBIOS buttons go to the server at once. `entries` gives the machine's PCI entries as they are now.
 * @param {HTMLElement} box
 * @param {string} vmId
 * @param {() => any[]} entries
 * @param {() => void} redraw
 */
export function bindGpuOptions(box, vmId, entries, redraw) {
  const entryOf = (el) => {
    const slot = /** @type {HTMLElement | null} */ (el.closest('[data-gpu]'))?.dataset.gpu;
    return entries().find((d) => d.slot === slot);
  };
  box.addEventListener('change', async (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    const entry = el.closest ? entryOf(el) : null;
    if (!entry) return;
    const opt = el.dataset.gpuOpt;
    if (opt) {
      if (el.checked) entry[opt] = true;
      else delete entry[opt];
      redraw();
      /** @type {HTMLElement | null} */ (
        box.querySelector(`[data-gpu="${entry.slot}"] [data-gpu-opt="${opt}"]`)
      )?.focus();
      return;
    }
    if (el.dataset.gpuRom !== 'upload' || !el.files?.[0]) return;
    try {
      await uploadRom(vmId, entry, el.files[0]);
      saved();
    } catch (err) {
      failed(err);
    }
    redraw();
  });
  box.addEventListener('click', async (e) => {
    const btn = /** @type {HTMLButtonElement | null} */ (
      /** @type {HTMLElement} */ (e.target).closest('button[data-gpu-rom]')
    );
    const entry = btn ? entryOf(btn) : null;
    if (!btn || !entry) return;
    btn.disabled = true;
    try {
      if (btn.dataset.gpuRom === 'read' ? await readRom(vmId, entry) : (await removeRom(vmId, entry), true)) saved();
    } catch (err) {
      failed(err);
    }
    redraw();
  });
}
