/**
 * Whether a machine's console offers "Remote desktop (RDP)" (ADR 0017): when the server says the
 * remote desktop service is on, or to someone who may turn it on. The window itself
 * (remote-desktop.js) and Apache Guacamole's client load only when the button is pressed.
 */
import { api } from '../../api.js';

/**
 * Whether this account has a right, by the server's rule ("*", "area:*" or the right itself), so a
 * control the server would refuse with a 403 is not shown. False while the account isn't known.
 */
export function userMay(need, user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && (user.scopes || user.user?.scopes)) || [];
  return scopes.includes('*') || scopes.includes(need) || scopes.includes(`${need.split(':')[0]}:*`);
}

/** Whether this account may turn the remote desktop service on (system:config). */
export function mayTurnOnRdp(user = /** @type {any} */ (globalThis).kibotoUser) {
  return userMay('system:config', user);
}

/**
 * Shows or hides the console's button for one machine; resolves to whether it shows. A later call
 * for another machine wins over an earlier answer still on its way. With `spiceBtn`, the same answer
 * shows "Screen with sound" (ADR 0031) when SPICE is on for the machine, or to someone who may turn
 * it on (vms:manage).
 */
export async function offerRemoteDesktop(btn, vmId, user = undefined, spiceBtn = null) {
  if (!btn) return false;
  const who = user === undefined ? /** @type {any} */ (globalThis).kibotoUser : user;
  for (const b of [btn, spiceBtn]) {
    if (!b) continue;
    b.hidden = true;
    b.dataset.vm = vmId;
  }
  let show;
  let spice = false;
  try {
    const info = await api.get(`/api/vms/${encodeURIComponent(vmId)}/desktop`);
    show = Boolean(info?.service) || mayTurnOnRdp(who);
    spice = Boolean(info?.spice) || userMay('vms:manage', who);
  } catch (err) {
    show = false;
  }
  if (spiceBtn && spiceBtn.dataset.vm === vmId) spiceBtn.hidden = !spice;
  if (btn.dataset.vm !== vmId) return false;
  btn.hidden = !show;
  return show;
}
