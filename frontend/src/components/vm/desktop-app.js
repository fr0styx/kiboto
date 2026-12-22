/**
 * "Desktop app" in a machine's console (ADR 0017): the machine's screen with sound in Remote Viewer
 * (virt-viewer) over SPICE. Turned on per machine (used from its next start); the file it hands out
 * carries a password that works for one minute, and Remote Viewer deletes it after reading it.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { openVmDialog } from './dialog.js';
import { mayManageVms } from './rights.js';
import { agentHintHtml, copyAgentLine, optionsHtml, saveOption } from './spice-extras.js';

/** What the dialog says about this machine's SPICE: missing part, off, or ready from the next start. */
export function spiceState(info) {
  if (!info?.spice_module) {
    return t('vmdesk.no_module', "This Kiboto is missing QEMU's SPICE part, so the desktop app can't be used yet.");
  }
  return info.spice
    ? t('vmdesk.on_hint', 'On. A machine that was running when you turned it on needs a restart first.')
    : t('vmdesk.off_hint', 'Off for this machine.');
}

function bodyHtml(info) {
  return html`<p>
      ${t(
        'vmdesk.intro',
        "Opens this machine's screen with sound in Remote Viewer (virt-viewer) on your computer, on the home network or the tailnet."
      )}
    </p>
    <label class="vmx-check"
      ><input type="checkbox" id="vmdesk-spice" ${info.spice ? 'checked' : ''} ${info.spice_module ? '' : 'disabled'} />
      <span>${t('vmdesk.toggle', 'Desktop app for this machine')}</span></label
    >
    <p class="vmx-hint" id="vmdesk-state">${spiceState(info)}</p>
    <div class="vm-spice-opts" id="vmdesk-opts">${optionsHtml(info, mayManageVms())}</div>
    <p class="vmx-hint">
      ${t(
        'vmdesk.file_hint',
        'The file works for one minute and is deleted once Remote Viewer has opened it. Remote Viewer is free for Windows and Linux (virt-viewer); on a Mac, use Screen with sound in the browser.'
      )}
    </p>
    <div id="vmdesk-agent">${agentHtml(info)}</div>`;
}

/** How the SPICE guest agent goes in (ADR 0031 B3), while SPICE is on for the machine. */
function agentHtml(info) {
  return info.spice && info.spice_module ? agentHintHtml(info.spice_agent) : '';
}

/** The "Desktop app" dialog for one machine ({id, name}). */
export async function openDesktopAppDialog(vm) {
  const base = `/api/vms/${encodeURIComponent(vm.id)}`;
  let info;
  try {
    info = await api.get(`${base}/desktop`);
  } catch (err) {
    showToast(err.message, 'error');
    return null;
  }
  const { modal, close } = openVmDialog({
    id: 'modal-vm-desktop-app',
    title: t('vmdesk.title', 'Open {name} in a desktop app', { name: vm.name }),
    body: bodyHtml(info),
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-x="cancel">
        ${t('diagnostics.close_btn', 'Close')}
      </button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-x="go">
        ${t('vmdesk.download', 'Download the connection file')}
      </button>`,
  });
  modal.querySelector('[data-x="cancel"]')?.addEventListener('click', close);
  // USB devices from the viewer's computer and screens (ADR 0031 B4): saved as they change
  modal.addEventListener('change', (e) => {
    const select = /** @type {HTMLSelectElement} */ (e.target);
    if (!select.dataset?.spiceOpt) return;
    saveOption(
      select,
      (body) => api.put(`${base}/desktop`, body),
      (next) => (info = next)
    );
  });
  modal.addEventListener('click', (e) => {
    const copy = /** @type {HTMLElement} */ (e.target).closest?.('[data-spice-copy]');
    if (copy) copyAgentLine(copy, info.spice_agent);
  });
  const box = /** @type {HTMLInputElement} */ (modal.querySelector('#vmdesk-spice'));
  box.addEventListener('change', async () => {
    try {
      info = await api.put(`${base}/desktop`, { spice: box.checked });
      const state = modal.querySelector('#vmdesk-state');
      if (state) state.textContent = spiceState(info);
      const agent = modal.querySelector('#vmdesk-agent');
      if (agent) agent.innerHTML = String(agentHtml(info));
      const opts = modal.querySelector('#vmdesk-opts');
      if (opts) opts.innerHTML = String(optionsHtml(info, mayManageVms()));
    } catch (err) {
      box.checked = !box.checked;
      showToast(err.message, 'error');
    }
  });
  const go = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-x="go"]'));
  go.addEventListener('click', async () => {
    go.disabled = true;
    try {
      await api.downloadBlob(`${base}/spice/file`, `${vm.id}.vv`, { method: 'POST' });
    } catch (err) {
      showToast(err.message, 'error');
    } finally {
      go.disabled = false;
    }
  });
  return modal;
}
