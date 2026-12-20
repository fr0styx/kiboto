/**
 * A machine's settings in sections with a side nav (VM redesign part 2, audit problem 3): the long
 * form of ~16 blocks becomes General, Processor & memory, Network, Disks, Display, Devices, Start-up,
 * Sharing and Advanced, Network near the top instead of last. The blocks keep their fields, ids and
 * handlers: each is moved into its section by a field it holds. On a phone the nav is a row that
 * scrolls sideways, with the cue (side-scroll.js, a chunk of its own).
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { scrollMotion } from '../../utils.js';

/** Each section and the fields whose blocks belong in it (first match wins, in this order). */
export const EDIT_SECTIONS = [
  { id: 'general', fields: ['#vm-edit-name', '#vm-edit-desc'] },
  { id: 'size', fields: ['#vm-edit-ram-slider', '#vm-edit-vcpu-slider', '#vm-edit-give-back'] },
  { id: 'network', fields: ['#vm-edit-network'] },
  { id: 'disks', fields: ['#vm-edit-secondary-disks-list', '#vm-edit-disk-bus'] },
  { id: 'display', fields: ['#vm-edit-video-adapter'] },
  { id: 'devices', fields: ['#vm-edit-host-usb-select', '#vm-edit-usb-list', '#vm-edit-pci-list'] },
  {
    id: 'startup',
    fields: [
      '#vm-edit-iso',
      'input[name="vm-edit-firmware"]',
      '#vm-edit-tpm',
      '#vm-edit-secure-boot',
      '#vm-edit-secure-hint',
      '#vm-edit-autostart-x',
    ],
  },
  { id: 'sharing', fields: ['#vm-edit-host-shares-list'] },
  { id: 'advanced', fields: ['#vm-edit-clip-channel'] },
];

export function sectionLabel(id) {
  return {
    general: t('vme.s_general', 'General'),
    size: t('vme.s_size', 'Processor & memory'),
    network: t('vme.s_network', 'Network'),
    disks: t('vme.s_disks', 'Disks'),
    display: t('vme.s_display', 'Display'),
    devices: t('vme.s_devices', 'Devices'),
    startup: t('vme.s_startup', 'Start-up'),
    sharing: t('vme.s_sharing', 'Sharing'),
    advanced: t('vme.s_advanced', 'Advanced'),
  }[id];
}

/** Each section's technical term, said second under its plain label (vmcv-c): the words a manual or
 *  a forum uses, so an expert finds the setting; the same in every language. */
const TERMS = {
  size: 'vCPU · RAM',
  network: 'NIC · bridge · NAT · VLAN',
  disks: 'virtio · SATA',
  display: 'VGA · virtio-gpu',
  devices: 'USB · PCI passthrough',
  startup: 'UEFI · BIOS · TPM',
  sharing: '9p',
  advanced: 'SPICE vdagent',
};

export const sectionTerm = (id) => TERMS[id] || '';

/** The section a block belongs in, or '' (it stays where it is, above the sections). */
function sectionOf(block) {
  for (const s of EDIT_SECTIONS) {
    if (s.fields.some((sel) => block.matches(sel) || block.querySelector(sel))) return s.id;
  }
  return '';
}

/** The blocks to sort: the body's own children, with the extra settings' box opened up into its rows. */
function blocksOf(body) {
  const out = [];
  for (const el of [...body.children]) {
    if (el.classList.contains('vmx-edit-extra')) {
      out.push(...[...el.children].map((c) => /** @type {HTMLElement} */ (c)));
      el.remove();
    } else out.push(/** @type {HTMLElement} */ (el));
  }
  return out;
}

function navHtml(ids) {
  return html`<nav class="vme-nav" aria-label="${t('vme.nav', 'Sections')}" data-i18n-aria-label="vme.nav">
    ${ids.map(
      (id) =>
        html`<button type="button" class="vme-nav-item" data-sec="${id}"><span class="vme-nav-label">${sectionLabel(id)}</span>${
          sectionTerm(id) ? html`<span class="vme-nav-term" translate="no">${sectionTerm(id)}</span>` : ''
        }</button>`
    )}
  </nav>`;
}

/** Puts the dialog's blocks into titled sections and adds the side nav. Safe to call twice. */
export function sectionize(modal) {
  const body = /** @type {HTMLElement | null} */ (modal.querySelector('.smart-modal-body'));
  if (!body || body.querySelector('.vme-sections')) return;
  const holder = document.createElement('div');
  holder.className = 'vme-sections';
  /** @type {Record<string, HTMLElement>} */
  const made = {};
  for (const block of blocksOf(body)) {
    const id = sectionOf(block);
    if (!id) continue; // the running note and anything new stay on top
    if (!made[id]) {
      const sec = document.createElement('section');
      sec.className = 'vme-sec';
      sec.id = `vme-sec-${id}`;
      sec.dataset.sec = id;
      sec.setAttribute('aria-labelledby', `vme-sec-${id}-h`);
      sec.innerHTML = String(
        html`<h4 class="vme-sec-title" id="vme-sec-${id}-h" tabindex="-1">${sectionLabel(id)}${
          sectionTerm(id) ? html` <span class="vme-sec-term" translate="no">${sectionTerm(id)}</span>` : ''
        }</h4>`
      );
      made[id] = sec;
    }
    made[id].append(block);
  }
  const ids = EDIT_SECTIONS.map((s) => s.id).filter((id) => made[id]);
  for (const id of ids) holder.append(made[id]);
  const layout = document.createElement('div');
  layout.className = 'vme-layout';
  layout.innerHTML = String(navHtml(ids));
  layout.append(holder);
  body.append(layout);
  modal.querySelector('.smart-modal-window')?.classList.add('vme-has-nav');
  const nav = /** @type {HTMLElement} */ (modal.querySelector('.vme-nav'));
  nav.querySelector('[data-sec]')?.setAttribute('aria-current', 'true');
  nav.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-sec]'));
    if (!btn) return;
    nav.querySelectorAll('[aria-current]').forEach((b) => b.removeAttribute('aria-current'));
    btn.setAttribute('aria-current', 'true');
    const sec = /** @type {HTMLElement | null} */ (holder.querySelector(`#vme-sec-${btn.dataset.sec}`));
    sec?.scrollIntoView?.({ block: 'start', behavior: scrollMotion() });
    /** @type {HTMLElement | null} */ (sec?.querySelector('.vme-sec-title'))?.focus({ preventScroll: true });
  });
  import('../../side-scroll.js').then((m) => m.watchSideScroll(nav)).catch(() => {});
}
