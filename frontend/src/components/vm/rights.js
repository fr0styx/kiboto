/**
 * What this account may do with virtual machines, by the server's own rule (userMay), so a control
 * the server would refuse with a 403 is not drawn (VM redesign, audit problem 17). While the account
 * is not known yet everything is drawn: the server still refuses, and an administrator's window is
 * never left without buttons because it opened before the account had loaded.
 */
import { userMay } from './rdp-offer.js';

const known = (user) => !!(user && (user.scopes || user.user?.scopes));

/** Start, stop, create, change, delete, snapshots, backups (vms:manage or system:config). */
export function mayManageVms(user = /** @type {any} */ (globalThis).kibotoUser) {
  if (!known(user)) return true;
  return userMay('vms:manage', user) || userMay('system:config', user);
}

/** Open a machine's screen or text console (vms:write, or the manage rights: the console ticket's rule). */
export function mayOpenConsole(user = /** @type {any} */ (globalThis).kibotoUser) {
  if (!known(user)) return true;
  return mayManageVms(user) || userMay('vms:write', user);
}

/** Change the host itself for machines: the IOMMU switch and the PCI cards kept for them (system:config). */
export function mayChangeHost(user = /** @type {any} */ (globalThis).kibotoUser) {
  if (!known(user)) return true;
  return userMay('system:config', user);
}
