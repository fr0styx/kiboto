/**
 * VMs → Devices: the PCI and graphics cards a machine can be given (ADR 0013). The devices as the
 * hardware groups them, with names, what each is used for now and why one can't go to a machine;
 * the checklist of what passthrough needs; on Kiboto OS "Turn on the IOMMU" and, per card, "Keep
 * this card for machines from the start" (off by default). Both ask for the admin's password and
 * take effect at the next start, which the person does. The Companion reads the page only.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showConfirmToast, showToast } from '../../toast.js';
import { isPrimaryHostRenderGpu, primaryRenderGpuBlastBannerHtml } from './gpu-blast.js';
import { askElevationPassword } from '../elevation-password.js';
import { openVmDialog } from './dialog.js';
import { mayChangeHost } from './rights.js';

const PASSWORD_NEEDED = 'vmpci_password_needed'; // gitleaks:allow (an error code)

/** A device's kind in words. */
export function kindWords(kind) {
  const words = {
    graphics: t('vmpci.k_graphics', 'Graphics card'),
    graphics_audio: t('vmpci.k_graphics_audio', 'Sound of a graphics card'),
    audio: t('vmpci.k_audio', 'Sound card'),
    media: t('vmpci.k_media', 'Media device'),
    usb: t('vmpci.k_usb', 'USB controller'),
    network: t('vmpci.k_network', 'Network card'),
    nvme: t('vmpci.k_nvme', 'NVMe drive'),
    storage: t('vmpci.k_storage', 'Drive controller'),
    bridge: t('vmpci.k_bridge', 'Bridge'),
  };
  return words[kind] || t('vmpci.k_other', 'PCI device');
}

/** What a device is used for now, in words. */
export function stateWords(dev) {
  switch (dev.state) {
    case 'in_use':
      return t('vmpci.s_in_use', 'In use by {vm}', { vm: dev.used_by || '' });
    case 'reserved':
      return t('vmpci.s_reserved', 'Kept for machines from the next start');
    case 'ready':
      return t('vmpci.s_ready', 'Ready for machines');
    case 'at_start':
      return t('vmpci.s_at_start', 'Used by this Kiboto ({driver}); goes to a machine when it starts', {
        driver: dev.driver || t('vm.pci_no_driver', 'no driver'),
      });
    default:
      return dev.driver
        ? t('vmpci.s_nas', 'Used by this Kiboto ({driver})', { driver: dev.driver })
        : t('vmpci.s_free', 'No driver');
  }
}

const WARNINGS = {
  apps_use: () =>
    t(
      'vmpci.w_apps',
      'An app uses this card for video or AI (Jellyfin, Frigate, Kib). It loses it while the machine runs.'
    ),
  may_not_reset: () =>
    t(
      'vmpci.w_reset',
      'This card may not reset: after its machine stops, this Kiboto may need a restart before it starts again.'
    ),
};

/** A device's warning (apps_use, may_not_reset) in words. */
export const warningWords = (w) => WARNINGS[w]?.() || w;

function firmwareWords(item) {
  return item.state === 'ok'
    ? t('vmpci.c_firmware_ok', 'The IOMMU is on in the firmware.')
    : t(
        'vmpci.c_firmware',
        'Turn on VT-d (Intel) or AMD-Vi / IOMMU (AMD) in the firmware settings. Kiboto can’t change them.'
      );
}

function flagsWords(item, cpu) {
  if (item.state === 'ok') return t('vmpci.c_flags_ok', 'The IOMMU is on in the system.');
  if (item.state === 'restart')
    return t('vmpci.c_flags_restart', 'The IOMMU is turned on. Restart this Kiboto to finish.');
  return cpu
    ? t('vmpci.c_flags', 'The IOMMU is off in the system. Kiboto can turn it on for the next start.')
    : t('vmpci.c_flags_cpu', 'The IOMMU is off in the system. Kiboto knows how to turn it on for Intel and AMD only.');
}

function vfioWords(item) {
  if (item.state === 'ok') return t('vmpci.c_vfio_ok', 'The driver that hands cards to machines (vfio-pci) is loaded.');
  if (item.state === 'restart') return t('vmpci.c_vfio_restart', 'vfio-pci loads at the next start.');
  return t('vmpci.c_vfio', 'vfio-pci loads when a machine with a card starts.');
}

function remapWords(item) {
  if (item.state === 'ok') return t('vmpci.c_remap_ok', 'Interrupt remapping is on.');
  if (item.state === 'firmware')
    return t(
      'vmpci.c_remap',
      'Interrupt remapping is off: some cards won’t work. Look for it in the firmware settings.'
    );
  return t('vmpci.c_remap_unknown', 'Kiboto can’t tell whether interrupt remapping is on.');
}

/** One checklist line in words. */
export function checkWords(item, cpu) {
  const words = { firmware: firmwareWords, flags: flagsWords, vfio: vfioWords, remap: remapWords }[item.id];
  if (words) return words(item, cpu);
  return t(
    'vmpci.c_above4g',
    'For large graphics cards, turn on “Above 4G decoding” and turn off CSM in the firmware settings.'
  );
}

const TAG = { ok: 'ok', restart: 'info', todo: 'warn', firmware: 'warn', check: 'plain' };

function tagWords(state) {
  return (
    {
      ok: t('vmpci.t_ok', 'Done'),
      restart: t('vmpci.t_restart', 'At the next start'),
      todo: t('vmpci.t_todo', 'To do'),
      firmware: t('vmpci.t_firmware', 'Firmware'),
    }[state] || t('vmpci.t_check', 'Check')
  );
}

function checklistHtml(page) {
  return html`<ul class="vmd-checks">
    ${(page.checklist || []).map(
      (c) => html`<li class="vmd-check" data-check="${c.id}">
        <span class="kb-tag kb-tag--${TAG[c.state] || 'plain'}">${tagWords(c.state)}</span>
        <span>${checkWords(c, page.cpu)}</span>
      </li>`
    )}
  </ul>`;
}

/** Why a device can't go to a machine, in the server's words ("" when it can): the Gaming PC's card
 *  picker says the same. */
export const whyWords = (dev) => (dev?.why ? t(dev.why_key, dev.why, { slot: dev.slot }) : '');

/** The extra line under the card the NAS shows its own screen on. */
export const consoleWhy = () =>
  t('vmpci.console_why', 'This Kiboto needs it for its own screen, its recovery menu and the start-up messages.');

function deviceHtml(dev, page) {
  const why = whyWords(dev);
  const canKeep =
    mayChangeHost() && page.managed && page.iommu && !dev.why && dev.kind !== 'bridge' && dev.kind !== 'graphics_audio';
  return html`<li class="vmd-dev${dev.why ? ' is-refused' : ''}" data-slot="${dev.slot}">
    <div class="vmd-dev-main">
      <strong>${dev.name || kindWords(dev.kind)}</strong>
      <span class="vmx-muted"
        >${kindWords(dev.kind)}${dev.vendor ? ` · ${dev.vendor}` : ''} ·
        <span translate="no">${dev.slot.replace(/^0000:/, '')}</span></span
      >
      <span class="vmd-state">${stateWords(dev)}</span>
      ${why ? html`<span class="vmd-why">${t('vmpci.why', 'Can’t go to a machine: {why}', { why })}</span>` : ''}
      ${dev.why === 'console_gpu' ? html`<span class="vmx-hint">${consoleWhy()}</span>` : ''}
      ${(dev.warnings || []).map((w) => html`<span class="vmd-warn">${warningWords(w)}</span>`)}
      ${isPrimaryHostRenderGpu(dev) ? primaryRenderGpuBlastBannerHtml(dev) : ''}
    </div>
    ${
      canKeep
        ? html`<label class="vmx-check vmd-keep">
            <input type="checkbox" data-keep="${dev.slot}" data-primary-gpu="${isPrimaryHostRenderGpu(dev) ? '1' : '0'}" ${dev.reserved ? 'checked' : ''} />
            <span>${t('vmpci.keep', 'Keep this card for machines from the start')}</span>
          </label>`
        : ''
    }
  </li>`;
}

function groupsHtml(page) {
  const groups = (page.groups || []).filter((g) => g.devices.some((d) => d.kind !== 'bridge'));
  if (!groups.length)
    return html`<p class="vmx-empty">
      ${t('vmpci.no_groups', 'No IOMMU groups yet: the IOMMU is off. Follow the list above.')}
    </p>`;
  return html`<div class="vmd-groups">
    ${groups.map(
      (g) => html`<section class="vmd-group" data-group="${g.group}">
        ${
          g.together
            ? html`<p class="vmx-hint">
                ${t('vmpci.together', 'These go to a machine together: the hardware can’t keep them apart.')}
              </p>`
            : ''
        }
        <ul class="vmd-devs">
          ${g.devices.filter((d) => d.kind !== 'bridge').map((d) => deviceHtml(d, page))}
        </ul>
      </section>`
    )}
  </div>`;
}

/** The page's markup from GET /api/vms/devices/pci. */
export function pageHtml(page) {
  const flags = (page.checklist || []).find((c) => c.id === 'flags');
  const companion = t(
    'vmpci.companion',
    'Kiboto runs in a container here, so it does not change the host’s drivers. On Unraid, use Tools → System Devices; on another Linux, bind the card to vfio-pci there and pass /dev/vfio to Kiboto’s container.'
  );
  return html`
    ${page.managed ? '' : html`<p class="vmx-hint vmd-companion">${companion}</p>`}
    <h3 class="vmd-h">${t('vmpci.needs', 'What passthrough needs')}</h3>
    ${checklistHtml(page)}
    ${
      page.managed && flags && flags.state === 'todo' && page.cpu && mayChangeHost()
        ? html`<button type="button" class="btn-pill-toggle is-small is-primary" data-iommu="on">
              ${t('vmpci.iommu_on', 'Turn on the IOMMU')}
            </button>
            <p class="vmx-hint">
              ${t('vmpci.iommu_hint', 'Kiboto adds the kernel settings for the next start. It never restarts by itself.')}
            </p>`
        : ''
    }
    <h3 class="vmd-h">${t('vmpci.devices', 'PCI devices')}</h3>
    ${
      page.names
        ? ''
        : html`<p class="vmx-hint">
            ${t('vmpci.no_names', 'Device names show once the PCI ID list (pciutils) is installed.')}
          </p>`
    }
    ${groupsHtml(page)}`;
}

/** Sends a change that needs the admin's password: asks for it when the server says so. */
export async function withPassword(url, body, words) {
  const send = (extra) => api.post(url, { ...body, ...extra });
  try {
    return await send({});
  } catch (e) {
    const err = /** @type {any} */ (e);
    if (err?.error !== PASSWORD_NEEDED) throw e;
    return askElevationPassword({ code_needed: Boolean(err?.body?.code_needed) }, (creds) => send(creds), words);
  }
}

export const passwordWords = (body) => ({
  title: t('vmpci.pw_title', 'Confirm with your password'),
  body,
  password: t('adminpw.password', 'Your password'),
  allow: t('adminpw.ok', 'Confirm'),
});

const failed = (err) =>
  showToast(t('vmpci.change_failed', 'Not changed: {error}', { error: err.message || err.detail }), 'error');

/** Opens VMs → Devices. */
export async function openVmDevicesPage() {
  const { modal } = openVmDialog({
    id: 'modal-vm-devices',
    title: t('vmpci.title', 'PCI and graphics cards'),
    body: html`<div class="vmd-body"><p class="vmx-muted">${t('vmpci.loading', 'Looking at the PCI devices…')}</p></div>`,
    wide: true,
  });
  const body = /** @type {HTMLElement} */ (modal.querySelector('.vmd-body'));
  const load = async () => {
    try {
      body.innerHTML = String(pageHtml(await api.get('/api/vms/devices/pci')));
    } catch (err) {
      body.textContent = t('vmpci.failed', 'Could not look at the PCI devices: {error}', {
        error: err.message || err.detail,
      });
    }
  };
  body.addEventListener('click', async (e) => {
    const btn = /** @type {HTMLButtonElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-iommu]'));
    if (!btn) return;
    btn.disabled = true;
    try {
      const words = passwordWords(t('vmpci.pw_iommu', 'Kiboto turns on the IOMMU for its next start.'));
      if (await withPassword('/api/vms/devices/iommu', { on: true }, words)) {
        showToast(t('vmpci.iommu_done', 'The IOMMU is turned on. Restart this Kiboto to finish.'), 'success');
      }
    } catch (err) {
      failed(err);
    }
    await load();
  });
  body.addEventListener('change', async (e) => {
    const box = /** @type {HTMLInputElement} */ (e.target);
    const slot = box?.dataset?.keep;
    if (!slot) return;
    const on = box.checked;
    if (on && box.dataset.primaryGpu === '1') {
      const ok = await new Promise((resolve) => {
        showConfirmToast(
          t(
            'vmgpu.blast_confirm',
            'This is the host primary GPU (/dev/dri/renderD128). Reserving it for VMs disables Cinema transcoding and Ask Kib OpenVINO iGPU acceleration on the host. Continue?'
          ),
          () => resolve(true),
          () => resolve(false)
        );
      });
      if (!ok) {
        box.checked = false;
        return;
      }
    }
    box.disabled = true;
    try {
      const words = passwordWords(
        on
          ? t('vmpci.pw_keep', 'From the next start, the card is kept for machines: this Kiboto no longer uses it.')
          : t('vmpci.pw_unkeep', 'From the next start, this Kiboto uses the card again until a machine starts with it.')
      );
      const done = await withPassword(`/api/vms/devices/pci/${encodeURIComponent(slot)}/reserve`, { on }, words);
      if (done && done.every_kernel === false) {
        // the running kernel's start-up image was made, an older kernel's was not
        showToast(
          t(
            'vmpci.keep_done_older',
            'Saved. Restart this Kiboto to finish. Older system versions in the boot menu do not keep the card.'
          ),
          'warning'
        );
      } else if (done) showToast(t('vmpci.keep_done', 'Saved. Restart this Kiboto to finish.'), 'success');
    } catch (err) {
      failed(err);
    }
    await load();
  });
  await load();
  return modal;
}
