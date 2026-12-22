/**
 * The Gaming PC (vm_presets "gaming"): Windows 11 as the Windows choice sets it up, with a graphics
 * card handed over whole (its sound part too) and the Windows speed settings on. The card picker
 * lists the graphics cards of VMs › Devices; one the page refuses is shown with the page's own
 * reason and can't be picked. Games are played over the network with Sunshine (in Windows) and
 * Moonlight (on the device you play on): Kiboto links to them and bundles neither. Only an
 * account that may change the host (system:config) sees it, as the server allows only that.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { consoleWhy, warningWords, whyWords } from './devices-page.js';
import { mayChangeHost } from './rights.js';

export const SUNSHINE_URL = 'https://app.lizardbyte.dev/Sunshine/';
export const MOONLIGHT_URL = 'https://moonlight-stream.org/';

/** The picker's tile: the Windows choice with a card. */
export function gamingTile() {
  return {
    key: 'windows:gaming',
    choice: 'windows',
    gaming: true,
    entry: null,
    name: t('vmgpu.tile', 'Gaming PC'),
    version: '',
    note: t('vmgpu.tile_note', 'Windows 11 with a graphics card · play with Moonlight'),
    group: 'desktop', // on Windows' shelf
  };
}

/** True when this account may make one (the tile is not drawn otherwise). */
export const mayMakeGamingPc = () => mayChangeHost();

/**
 * The graphics cards of VMs › Devices (GET /api/vms/devices/pci), each with the page's reason when
 * it can't go to a machine.
 * @param {any} page
 * @returns {{ slot: string, name: string, ok: boolean, why: string, notes: string[] }[]}
 */
export function gpuChoices(page) {
  return (page?.groups || [])
    .flatMap((g) => g?.devices || [])
    .filter((d) => d?.kind === 'graphics')
    .map((d) => ({
      slot: String(d.slot || '').replace(/^0000:/, ''),
      name: [d.vendor, d.name].filter(Boolean).join(' ') || t('vmpci.k_graphics', 'Graphics card'),
      ok: !d.why,
      why: whyWords(d),
      notes: [...(d.why === 'console_gpu' ? [consoleWhy()] : []), ...(d.warnings || []).map(warningWords)],
    }));
}

/** Reads the cards once for the wizard; an older server or a NAS without IOMMU gives none. */
export async function loadGpus(s) {
  const page = await api.get('/api/vms/devices/pci').catch(() => null);
  s.gpus = gpuChoices(page);
  s.gpuIommu = !!page?.iommu;
  if (!s.gpuSlot) s.gpuSlot = s.gpus.find((g) => g.ok)?.slot || '';
}

/** The card picker and the streaming note, under the Windows details. */
export function gamingHtml(s) {
  const list = s.gpus;
  let body;
  if (!Array.isArray(list))
    body = html`<p class="vmx-hint" role="status">${t('vmgpu.looking', 'Looking for graphics cards…')}</p>`;
  else if (!list.length)
    body = html`<p class="vmx-note is-warn">${
      s.gpuIommu
        ? t('vmgpu.no_cards', 'This Kiboto has no graphics card a machine can have. VMs › Devices shows what it has.')
        : t('vmgpu.no_iommu', 'Turn on the IOMMU in VMs › Devices first: cards can only go to machines with it.')
    }</p>`;
  else
    body = html`${list.map(
      (g) => html`<label class="vmx-radio">
        <input type="radio" name="vmx-gpu" value="${g.slot}" ${g.slot === s.gpuSlot && g.ok ? 'checked' : ''} ${g.ok ? '' : 'disabled'} />
        <span><span class="vmgpu-name"><strong>${g.name}</strong> <span class="vmx-muted" translate="no">${g.slot}</span></span>
          ${g.why ? html`<span class="vmx-hint">${g.why}</span>` : ''}
          ${g.notes.map((n) => html`<span class="vmx-hint">${n}</span>`)}</span>
      </label>`
    )}`;
  return html`<fieldset class="vmx-choices vm-gaming-gpu"><legend>${t('vmgpu.pick', 'Graphics card for the machine')}</legend>
      ${body}
      <p class="vmx-hint">${t('vmgpu.whole', 'The card goes with its sound part (HDMI audio). Kiboto also turns on the Windows speed settings.')}</p>
    </fieldset>
    <div class="vmx-note" role="note">${t('vmgpu.stream', 'To play, install Sunshine in Windows and Moonlight on the computer, TV or phone you play on. Kiboto doesn’t install them.')}
      <a href="${SUNSHINE_URL}" target="_blank" rel="noopener noreferrer">${t('vmgpu.sunshine', 'Sunshine (LizardByte)')}</a> ·
      <a href="${MOONLIGHT_URL}" target="_blank" rel="noopener noreferrer">${t('vmgpu.moonlight', 'Moonlight')}</a></div>`;
}

/** Reads the picked card back. */
export function readGaming(root, s) {
  const picked = /** @type {HTMLInputElement | null} */ (root.querySelector('input[name="vmx-gpu"]:checked'));
  s.gpuSlot = picked ? picked.value : '';
}

/** What stops a Gaming PC, or "". */
export function gamingProblem(s) {
  return s.gpuSlot ? '' : t('vmgpu.need_card', 'Choose the graphics card the machine gets.');
}

/** The request's Gaming PC parts: the preset, the card and the Windows speed settings. */
export function gamingPayload(body, s) {
  const card = (s.gpus || []).find((g) => g.slot === s.gpuSlot);
  return {
    ...body,
    preset: 'gaming',
    windows_speed: true,
    pci_passthrough: [{ slot: s.gpuSlot, name: card?.name || '', all_functions: true }],
  };
}

/** The review row and the step Create takes. */
export const gamingReview = (s) => [
  t('vmgpu.r_card', 'Graphics card'),
  `${(s.gpus || []).find((g) => g.slot === s.gpuSlot)?.name || ''} (${s.gpuSlot})`,
];
export const gamingStep = () =>
  t('vmgpu.do', 'Give it the graphics card with its sound, and turn on the Windows speed settings');
