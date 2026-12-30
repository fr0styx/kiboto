/**
 * Host primary render GPU passthrough blast-radius detection and warning banner (Wave 2).
 * Kept as a leaf module so both devices-page.js and gpu-options.js/edit-modal.js can share it
 * without creating circular imports.
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** A display device (class 03xx): a graphics card or a 3D controller. */
export const isDisplayDevice = (dev) => /^(0x)?03/.test(String(dev?.class_code || ''));

/**
 * Returns true if the PCI device is the host's primary render GPU (/dev/dri/renderD128 or boot VGA),
 * whose passthrough pauses Cinema hardware transcoding and Ask Kib OpenVINO iGPU acceleration.
 * @param {any} dev
 */
export function isPrimaryHostRenderGpu(dev) {
  if (!dev) return false;
  if (dev.is_primary_render_gpu) return true;
  if (Array.isArray(dev.render_nodes) && dev.render_nodes.includes('renderD128')) return true;
  if (!isDisplayDevice(dev)) return false;
  return Boolean(dev.boot_vga || (Array.isArray(dev.warnings) && dev.warnings.includes('apps_use')));
}

/** Plain-English blast-radius warning banner for host primary render GPU passthrough. */
export function primaryRenderGpuBlastBannerHtml(dev, opts = {}) {
  const slot = dev?.slot || '';
  const ack = Boolean(opts.requireAck);
  const acked = Boolean(opts.acked);
  return html`<div class="vm-gpu-blast-warn" role="alert" data-gpu-blast-warn="${slot}">
    <strong class="vm-gpu-blast-title">${t('vmgpu.blast_title', 'Host primary GPU (/dev/dri/renderD128)')}</strong>
    <p class="vm-gpu-blast-desc">${t(
      'vmgpu.blast_desc',
      'Passing this graphics card through to a VM will stop Cinema hardware transcoding and Ask Kib OpenVINO iGPU acceleration while the machine runs, and may disrupt the local display.'
    )}</p>
    ${
      ack
        ? html`<label class="vmx-check vm-gpu-blast-ack">
            <input type="checkbox" data-gpu-blast-ack="${slot}" ${acked ? 'checked' : ''} />
            <span>${t('vmgpu.blast_ack', 'I understand host transcoding and local AI GPU acceleration will pause while this machine runs.')}</span>
          </label>`
        : ''
    }
  </div>`;
}
