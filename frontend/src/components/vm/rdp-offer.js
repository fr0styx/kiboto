/**
 * Whether a machine's console offers "Remote desktop (RDP)" (ADR 0017): when the server says the
 * remote desktop service is on, or to someone who may turn it on. The window itself
 * (remote-desktop.js) and Apache Guacamole's client load only when the button is pressed.
 */
import { api } from '../../api.js';

/** Whether this account may turn the remote desktop service on (system:config). */
export function mayTurnOnRdp(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && (user.scopes || user.user?.scopes)) || [];
  return scopes.includes('*') || scopes.includes('system:config');
}

/**
 * Shows or hides the console's button for one machine; resolves to whether it shows. A later call
 * for another machine wins over an earlier answer still on its way.
 */
export async function offerRemoteDesktop(btn, vmId, user = undefined) {
  if (!btn) return false;
  btn.hidden = true;
  btn.dataset.vm = vmId;
  let show;
  try {
    const info = await api.get(`/api/vms/${encodeURIComponent(vmId)}/desktop`);
    show =
      Boolean(info?.service) || mayTurnOnRdp(user === undefined ? /** @type {any} */ (globalThis).kibotoUser : user);
  } catch (err) {
    show = false;
  }
  if (btn.dataset.vm !== vmId) return false;
  btn.hidden = !show;
  return show;
}
